"""Command-line entry points for AI-36-PDF."""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Mapping
from decimal import Decimal
from pathlib import Path
from typing import Any, Sequence

from .candidates import merge_candidate_groups
from .catalogs import classify_object_scope
from .decision_rules import decision_context_for_document, decisions_for_workbook
from .header_facts import extract_header_fact_groups
from .header_mapping import build_structured_header_bindings
from .mapping import map_structured_facts
from .metadata import load_project_metadata
from .pdf_extract import PDFExtractConfig, PaddleOCRAdapter, extract_pdf
from .structured_facts import build_structured_facts
from .template import derive_blank_template, export_workbook
from .validation import KINDS, require_valid, validate_payload


def _read_json(path: str | Path) -> Any:
    def reject_constant(value: str) -> None:
        raise ValueError(f"non-finite JSON number: {value}")
    return json.loads(Path(path).read_text(encoding="utf-8"), parse_constant=reject_constant)


def _write_json(path: str | Path, payload: Any) -> None:
    destination = Path(path).expanduser().resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    with destination.open("x", encoding="utf-8") as stream:
        stream.write(text)


def _page_numbers(value: str) -> tuple[int, ...]:
    """Parse a comma-separated 1-based page selection."""
    try:
        pages = tuple(int(item.strip()) for item in value.split(","))
    except (TypeError, ValueError) as exc:
        raise argparse.ArgumentTypeError("expected comma-separated page numbers") from exc
    if not pages or any(number < 1 for number in pages):
        raise argparse.ArgumentTypeError("page numbers must be positive")
    return pages


def _positive_int(value: str) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise argparse.ArgumentTypeError("expected a positive integer") from exc
    if number < 1:
        raise argparse.ArgumentTypeError("value must be a positive integer")
    return number


def _load_layouts(path: str | Path | None) -> dict[int, tuple[Mapping[str, Any], ...]]:
    """Read a page-keyed grid file: {"22": [layout, ...]}."""
    if path is None:
        return {}
    source = Path(path).expanduser().resolve()
    if not source.is_file():
        raise FileNotFoundError(source)
    payload = json.loads(source.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or not payload:
        raise ValueError("table layouts file must be a nonempty object keyed by page number")
    layouts: dict[int, tuple[Mapping[str, Any], ...]] = {}
    for key, value in payload.items():
        try:
            page = int(key)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"layout key {key!r} is not a page number") from exc
        if page < 1:
            raise ValueError(f"layout key {key!r} must be a positive page number")
        if not isinstance(value, list) or not value:
            raise ValueError(f"layout for page {key} must be a nonempty array of grids")
        layouts[page] = tuple(value)
    return layouts


def _extract(args: argparse.Namespace) -> int:
    ocr_config = {"text_det_limit_side_len": args.limit} if args.ocr == "paddle" else {}
    adapter = PaddleOCRAdapter(config=ocr_config) if args.ocr == "paddle" else None
    result = extract_pdf(
        args.input,
        render_dir=args.render_dir,
        ocr_adapter=adapter,
        config=PDFExtractConfig(
            render_dpi=args.dpi,
            ocr_config=ocr_config,
            ocr_pages=args.ocr_pages,
            max_pages=args.max_pages,
            max_pixels=args.max_pixels,
            checkpoint_dir=args.checkpoint_dir,
            table_layouts=args.table_layouts,
        ),
    )
    require_valid("extracted_document", result)
    _write_json(args.output, result)
    print(json.dumps({"document": result["document"], "review_issues": len(result["review_issues"])}))
    return 0


def _resolve(args: argparse.Namespace) -> int:
    extracted = _read_json(args.input)
    require_valid("extracted_document", extracted)
    sag_factor = Decimal(args.sag_factor) if args.sag_factor is not None else None
    project_metadata = (
        load_project_metadata(
            args.metadata,
            expected_document_sha256=extracted["document"]["sha256"],
        )
        if args.metadata
        else None
    )
    project_entity_id = (
        f"project:{project_metadata['object_id']}:pd:{project_metadata['pd_id']}"
        if project_metadata is not None
        else f"project:doc:{extracted['document']['sha256']}"
    )
    groups = merge_candidate_groups(extracted)
    groups.extend(
        extract_header_fact_groups(extracted, project_entity_id=project_entity_id)
    )
    evidence_pages = []
    for page in extracted.get("pages", ()):
        if not isinstance(page, Mapping) or page.get("page") is None:
            continue
        native = page.get("native_text")
        ocr = page.get("ocr")
        has_native = (
            isinstance(native, Mapping)
            and native.get("status") == "usable"
            and bool(str(native.get("text") or "").strip() or native.get("blocks"))
        )
        has_ocr = (
            isinstance(ocr, Mapping)
            and ocr.get("status") == "success"
            and bool(ocr.get("blocks"))
        )
        if has_native or has_ocr or page.get("tables"):
            evidence_pages.append(int(page["page"]))
    decision_context = decision_context_for_document(
        extracted["document"]["sha256"], evidence_pages=evidence_pages
    )
    result = build_structured_facts(
        extracted,
        groups,
        sag_factor=sag_factor,
        project_metadata=project_metadata,
        customer_decision_context=decision_context,
    )
    require_valid("structured_facts", result)
    _write_json(args.output, result)
    print(json.dumps({
        "facts": len(result["facts"]),
        "unbound_components": len(result["unbound_components"]),
        "derivations": len(result["derivations"]),
        "review_issues": len(result["review_issues"]),
    }))
    return 0


def _template_profile(args: argparse.Namespace) -> int:
    profile = derive_blank_template(
        args.source,
        args.blank,
        template_id=args.template_id,
        body_start_row=args.body_start_row,
        body_start_rows=_read_json(args.sheet_body_start_rows) if getattr(args,'sheet_body_start_rows',None) else None,
        other_materials_sheets=getattr(args, 'other_materials_sheet', ()),
        notes_sheets=getattr(args, 'notes_sheet', ()),
        notes_capacity=getattr(args, 'notes_capacity', 128),
        notes_layout=getattr(args, 'notes_layout', 'compact'),
        parent_profile=_read_json(args.parent_profile) if getattr(args, 'parent_profile', None) else None,
    )
    require_valid("template_profile", profile)
    _write_json(args.output, profile)
    print(json.dumps({"profile_id": profile["profile_id"], "blank_template_sha256": profile["blank_template_sha256"]}))
    return 0


def _export(args: argparse.Namespace) -> int:
    structured = _read_json(args.facts)
    profile = _read_json(args.profile)
    require_valid("structured_facts", structured)
    require_valid("template_profile", profile)
    binding_payload = _read_json(args.bindings)
    bindings = binding_payload.get("bindings", binding_payload) if isinstance(binding_payload, dict) else binding_payload
    row_entities = binding_payload.get("row_entities", {}) if isinstance(binding_payload, dict) else {}
    if not isinstance(bindings, list):
        raise ValueError("bindings input must be an array or an object with a bindings array")
    if not isinstance(row_entities, Mapping) or any(
        not isinstance(rows, Mapping) for rows in row_entities.values()
    ):
        raise ValueError("row_entities must map sheet names to row/entity_id maps")
    bindings = list(bindings)
    if args.project_header_sheet:
        sheet_profile = profile.get("sheets", {}).get(args.project_header_sheet)
        if not isinstance(sheet_profile, Mapping):
            raise ValueError(f"project-header sheet {args.project_header_sheet!r} is not registered in profile")
        row = args.project_header_row or int(sheet_profile["body_start_row"])
        project_entities = {
            fact.get("entity_id")
            for fact in structured.get("facts", [])
            if isinstance(fact, Mapping)
            and fact.get("field_key", "").startswith("project.")
            and fact.get("entity_id")
        }
        if len(project_entities) == 1:
            entity_id = next(iter(project_entities))
            auto_bindings = build_structured_header_bindings(
                structured.get("facts", []),
                project_entity_id=str(entity_id),
                sheet=args.project_header_sheet,
                row=row,
                profile=profile,
            )
            for generated in auto_bindings:
                conflicts = [
                    existing for existing in bindings
                    if existing.get("sheet") == generated["sheet"]
                    and existing.get("cell") == generated["cell"]
                ]
                if conflicts and generated not in conflicts:
                    raise ValueError(
                        f"project-header binding {generated['sheet']}!{generated['cell']} "
                        "conflicts with explicit bindings"
                    )
                if not conflicts:
                    bindings.append(generated)
    mapping = map_structured_facts(
        structured, profile, bindings=bindings, row_entities=row_entities
    )
    trace = {"schema_version": "1.0.0", "entries": mapping["mapping_trace"]}
    require_valid("mapping_trace", trace)
    result = export_workbook(args.template, args.output, profile, writes=mapping["writes"])
    trace_path = args.trace or str(Path(args.output).with_suffix(".mapping_trace.json"))
    validation_path = args.validation or str(Path(args.output).with_suffix(".validation_report.json"))
    _write_json(trace_path, trace)
    validation = dict(result["validation_report"])
    validation["review_issues"] = mapping["review_issues"]
    template_decisions = decisions_for_workbook(profile.get("source_workbook_sha256", ""))
    validation["applied_customer_decision_ids"] = sorted({
        *mapping["applied_customer_decision_ids"],
        *(decision["decision_id"] for decision in template_decisions),
    })
    require_valid("validation_report", validation)
    _write_json(validation_path, validation)
    print(json.dumps({"output": result["output_path"], "writes": len(mapping["writes"]), "review_issues": len(mapping["review_issues"])}))
    return 0


def _validate(args: argparse.Namespace) -> int:
    errors = validate_payload(args.kind, _read_json(args.input))
    print(json.dumps({"contract": args.kind, "valid": not errors, "errors": errors}, ensure_ascii=False))
    return int(bool(errors))


def _scope(args: argparse.Namespace) -> int:
    scope = classify_object_scope(
        args.object_type,
        args.object_types,
        args.voltage_groups,
        voltage_group=args.voltage_group,
    )
    _write_json(args.output, {"schema_version": "1.0.0", "object_scope": scope.to_dict()})
    print(json.dumps({"status": scope.status, "object_view": scope.object_view,
                      "voltage_group": scope.voltage_group,
                      "review_issues": len(scope.issues)}, ensure_ascii=False))
    return 0


def _llm_suggest(args: argparse.Namespace) -> int:
    from .llm_suggestions import build_evidence_records, suggest_from_extracted
    from .openrouter import OpenRouterClient, OpenRouterConfig, load_local_env

    load_local_env()
    extracted = _read_json(args.input)
    require_valid("extracted_document", extracted)
    if not build_evidence_records(extracted):
        raise ValueError("extracted document has no text evidence for LLM review")
    config = OpenRouterConfig.from_env()
    result = suggest_from_extracted(
        extracted, OpenRouterClient(config), model=config.model,
    )
    _write_json(args.output, result)
    print(json.dumps({
        "provider": "openrouter", "model": config.model,
        "suggestions": len(result["suggestions"]),
        "unresolved_questions": len(result["unresolved_questions"]),
        "status": result["status"],
    }, ensure_ascii=False))
    return 0


def _aisks_ingest(args: argparse.Namespace) -> int:
    from .aisks import AISClient, AISError
    from .aisks_db import fetch_documents
    from .aisks_ingest import IngestRun, build_metadata, file_hash, select_document

    if Path(args.env_file).is_file():
        try:
            from dotenv import load_dotenv
        except ImportError:
            raise AISError("Install the aisks extra to load the local env file") from None
        load_dotenv(args.env_file, override=False)
    required = ("AISKS_DB_DSN", "AISKS_LOGIN", "AISKS_PASSWORD")
    missing = [name for name in required if not os.environ.get(name)]
    if missing:
        raise AISError("Missing configuration: " + ", ".join(missing))
    tls_setting = os.environ.get("AISKS_INSECURE_TLS", "false").lower()
    if tls_setting not in {"true", "false"}:
        raise AISError("AISKS_INSECURE_TLS must be true or false")
    insecure = args.insecure or tls_setting == "true"
    if insecure:
        print("WARNING: AIS KS certificate verification is disabled for this client only", file=sys.stderr)
    rows = fetch_documents(
        dsn=os.environ["AISKS_DB_DSN"], object_code=args.object_code,
        limit=args.db_limit, include_catalogs=args.with_catalogs,
    )
    rows = select_document(rows, object_code=args.object_code, pd_id=args.pd_id)
    # SQL attachment IDs are candidates, not proof of the main API file identity.
    rows = sorted(rows, key=lambda row: (row["pd_id"], row["file_id"]))
    base_url = os.environ.get("AISKS_BASE_URL", "https://aisks.netcom.corp").rstrip("/")
    # Validate public configuration before putting anything in a checkpoint.
    client = AISClient(
        base_url=base_url, insecure=insecure,
        ca_file=os.environ.get("AISKS_CA_FILE") or None,
        fingerprint=os.environ.get("AISKS_FINGERPRINT") or None,
    )
    context = {
        "base_url": base_url, "records": rows, "api_file_type": "main",
        "attachment_identity": "unverified_main_file", "insecure_tls": insecure,
        "extraction": {"ocr": args.ocr, "dpi": args.dpi, "limit": args.limit,
                       "ocr_pages": list(args.ocr_pages) if args.ocr_pages else None,
                       "max_pages": args.max_pages, "max_pixels": args.max_pixels,
                       "table_layouts": args.table_layouts, "sag_factor": args.sag_factor},
    }
    # JSON roundtrip canonicalizes numeric page keys in table layouts.
    context = json.loads(json.dumps(context, ensure_ascii=False, allow_nan=False))
    with IngestRun(Path(args.output), context) as run:
        def download(path):
            client.login(os.environ["AISKS_LOGIN"], os.environ["AISKS_PASSWORD"])
            client.download_main(rows[0]["pd_id"], path)
        pdf = run.artifact("source.pdf", download)
        digest = file_hash(pdf)
        metadata = run.artifact("project_metadata.json", lambda path: _write_json(
            path, build_metadata(rows, document_sha256=digest),
        ))
        load_project_metadata(metadata, expected_document_sha256=digest)
        extracted = run.artifact("extracted_document.json", lambda path: _extract(argparse.Namespace(
            input=str(pdf), output=str(path), render_dir=str(run.output / "renders"),
            checkpoint_dir=str(run.output / "ocr_checkpoint"), ocr=args.ocr,
            dpi=args.dpi, limit=args.limit, ocr_pages=args.ocr_pages,
            max_pages=args.max_pages, max_pixels=args.max_pixels, table_layouts=args.table_layouts,
        )))
        run.artifact("structured_facts.json", lambda path: _resolve(argparse.Namespace(
            input=str(extracted), output=str(path), metadata=str(metadata), sag_factor=args.sag_factor,
        )))
        page_records = _read_json(extracted)["pages"]
        readable = sum(
            page.get("native_text", {}).get("status") == "usable"
            or page.get("ocr", {}).get("status") == "success" for page in page_records
        )
        print(json.dumps({"output":str(run.output), "pd_id":rows[0]["pd_id"],
                          "download_type":"main", "attachment_identity":"unverified",
                          "readable_pages":readable, "total_pages":len(page_records),
                          "full_page_coverage":readable == len(page_records)}, ensure_ascii=False))
    return 0


def _semantic_map(args: argparse.Namespace) -> int:
    """Experimental source-quoted semantic mapping; never edits a workbook."""
    from .discovery import validate_discovery
    from .llm_batch import _digest
    from .semantic_mapping import (PROMPT_VERSION, build_context, run_semantic_mapping,
                                   validate_semantic_artifact)
    extracted = _read_json(args.input)
    require_valid('extracted_document', extracted)
    profile = _read_json(args.profile)
    require_valid('template_profile', profile)
    if args.sheet not in profile['sheets']:
        raise ValueError('Selected sheet is not registered in the profile')
    discovery = _read_json(args.discovery)
    validate_discovery(extracted, discovery)
    context = build_context(extracted, profile, args.sheet, discovery)
    output = Path(args.output)
    if args.response:
        response = _read_json(args.response)
        if not isinstance(response, dict) or set(response) != {'items', 'questions'}:
            raise ValueError('saved semantic response must contain items and questions')
        artifact = {
            'schema_version': '1.0.0',
            'source_document_sha256': extracted['document']['sha256'],
            'extracted_sha256': _digest(extracted),
            'profile_sha256': _digest(profile),
            'profile_id': profile.get('profile_id'),
            'sheet': args.sheet,
            'provider': 'replay',
            'model': args.model or 'saved-response',
            'prompt_version': PROMPT_VERSION,
            'items': response['items'],
            'questions': response['questions'],
            'rejected_items': [],
        }
    else:
        if not args.allow_external_llm:
            raise ValueError('semantic-map requires --allow-external-llm or --response')
        from .openrouter import OpenRouterClient, OpenRouterConfig, load_local_env
        load_local_env(args.env_file)
        config = OpenRouterConfig.from_env()
        model = args.model or config.model
        if model != config.model:
            raise ValueError('--model must match OPENROUTER_MODEL for this experiment')
        client = OpenRouterClient(config)
        artifact = run_semantic_mapping(
            extracted, client, model=model, profile=profile, context=context,
            checkpoint_dir=args.checkpoint_dir or str(output.with_suffix('.semantic_checkpoint')),
            sheet=args.sheet, max_request_bytes=args.max_request_bytes)
    # Preserve per-item rejections in offline replay rather than aborting
    # before valid sibling proposals can reach the exporter.
    artifact = validate_semantic_artifact(extracted, artifact, profile, args.sheet, context)
    _write_json(output, artifact)
    print(json.dumps({'output': str(output), 'items': len(artifact['items']),
                      'questions': len(artifact['questions']),
                      'provider': artifact['provider'], 'model': artifact['model']}, ensure_ascii=False))
    return 0


def _discover(args: argparse.Namespace) -> int:
    """Run the existing object-discovery stage without touching a workbook."""
    from .discovery import run_discovery, validate_discovery
    extracted = _read_json(args.input)
    require_valid('extracted_document', extracted)
    if not args.allow_external_llm:
        raise ValueError('discover requires --allow-external-llm')
    from .openrouter import OpenRouterClient, OpenRouterConfig, load_local_env
    load_local_env(args.env_file)
    config = OpenRouterConfig.from_env()
    model = args.model or config.model
    if model != config.model:
        raise ValueError('--model must match OPENROUTER_MODEL for this run')
    output = Path(args.output)
    client = OpenRouterClient(config)
    artifact = run_discovery(
        extracted, client, model=model,
        checkpoint_dir=args.checkpoint_dir or str(output.with_suffix('.discovery_checkpoint')),
        max_request_bytes=args.max_request_bytes)
    validate_discovery(extracted, artifact)
    _write_json(output, artifact)
    print(json.dumps({'output': str(output), 'items': len(artifact['items']),
                      'questions': len(artifact['questions']),
                      'rejected': len(artifact.get('rejected_items', [])),
                      'provider': artifact['provider'], 'model': artifact['model']},
                     ensure_ascii=False))
    return 0


def _complete(args: argparse.Namespace) -> int:
    from .completion import prepare_completion, write_review_workbook

    output = Path(args.output)
    suffixes = ('.xlsx', '.review.xlsx', '.facts.json', '.bindings.json', '.review.json',
                '.mapping_trace.json', '.validation_report.json', '.questions.md', '.verification.json')
    if any(output.with_suffix(suffix).exists() for suffix in suffixes):
        raise ValueError('Completion output or companion exists; choose a new output path')
    extracted = _read_json(args.input)
    refinement = getattr(args, 'refine_regions', None)
    if refinement:
        from .ocr_refinement import refine_ocr_regions, TesseractTableRecognizer
        require_valid('extracted_document', extracted)
        extracted = refine_ocr_regions(extracted, _read_json(refinement),
                                      output_dir=Path(args.output).with_suffix('.ocr_refinement'),
                                      recognizer=TesseractTableRecognizer())
        require_valid('extracted_document', extracted)
    profile = _read_json(args.profile)
    notes_enabled = bool(profile.get('sheets', {}).get(args.sheet, {}).get('notes'))
    if getattr(args, 'require_notes', False) and not notes_enabled:
        raise ValueError('Notes require a registered Примечания template/profile')
    metadata = (load_project_metadata(args.metadata,
                                      expected_document_sha256=extracted['document']['sha256'])
                if getattr(args, 'metadata', None) else None)
    for name, sheet_profile in profile.get('sheets',{}).items():
        if name.startswith('КЛ-') and sheet_profile.get('body_start_row') != 3:
            raise ValueError('Completion requires a clean per-sheet template: КЛ data must start at row 3; use canonical v6')
    suggestions_path = getattr(args, 'llm_suggestions', None)
    suggestions = _read_json(suggestions_path) if suggestions_path else None
    if suggestions is not None:
        require_valid('llm_suggestions', suggestions)
    discovery_path = getattr(args, 'discovery', None)
    corrections_path = getattr(args, 'visual_corrections', None)
    corrections = _read_json(corrections_path)['corrections'] if corrections_path else ()
    plan_bindings_path = getattr(args, 'plan_bindings', None)
    plan_bindings = _read_json(plan_bindings_path)['verified_plan_bindings'] if plan_bindings_path else None
    standard_path = getattr(args, 'standard_applications', None)
    standard_applications = _read_json(standard_path) if standard_path else ()
    facts, bindings, review = prepare_completion(extracted, metadata, profile,
        sheet=args.sheet, llm_suggestions=suggestions,
        discovery=_read_json(discovery_path) if discovery_path else None,
        visual_corrections=corrections, verified_plan_bindings=plan_bindings,
        standard_applications=standard_applications)
    semantic_path = getattr(args, 'semantic_mapping', None)
    if semantic_path:
        import hashlib
        from .semantic_mapping import apply_semantic_mapping
        facts, bindings, review = apply_semantic_mapping(
            extracted, facts, bindings, review, profile, _read_json(semantic_path))
        review['explicit_semantic_mapping'] = {
            'path': str(Path(semantic_path).resolve()),
            'sha256': hashlib.sha256(Path(semantic_path).read_bytes()).hexdigest(),
            'mode': 'experimental_source_quoted_semantic_mapping',
        }
    if plan_bindings_path:
        import hashlib
        review['explicit_plan_bindings'] = {'path':str(Path(plan_bindings_path).resolve()),
            'sha256':hashlib.sha256(Path(plan_bindings_path).read_bytes()).hexdigest()}
    if standard_path:
        import hashlib
        review['explicit_standard_applications'] = {
            'path':str(Path(standard_path).resolve()),
            'sha256':hashlib.sha256(Path(standard_path).read_bytes()).hexdigest(),
            'mode':'explicit_saved_source_bound_applications'}
    if corrections_path:
        import hashlib
        review['explicit_visual_corrections'] = {
            'path':str(Path(corrections_path).resolve()),
            'sha256':hashlib.sha256(Path(corrections_path).read_bytes()).hexdigest(),
            'mode':'explicit_saved_source_bound_readings'}
    if getattr(args, 'verify_numeric', False):
        from .numeric_cell_ocr import verify_numeric_cells, annotate_numeric_rows
        reports = verify_numeric_cells(extracted, review['logical_engineering_rows'],
                                       output_dir=Path(args.output).with_suffix('.numeric_checkpoint'))
        review['numeric_verifications'] = reports
        review['logical_engineering_rows'] = annotate_numeric_rows(review['logical_engineering_rows'], reports)
    pdf_only = bool(getattr(args, 'pdf_only', False))
    review['source_boundary'] = {'mode':('pdf_only_no_metadata' if metadata is None else
                                         ('pdf_only' if pdf_only else 'pdf_with_metadata')),
                                'excluded_field_keys':[], 'generated_ordinal_cells':[]}
    if pdf_only:
        excluded_keys = {'project.object_code', 'commissioning.date'}
        if metadata is None:
            # A customer, design office or signatory is not the AIS asset
            # holder/department. Keep PDF readings in the review, not C/D.
            excluded_keys.update({'project.branch', 'project.department'})
        excluded_ids = {f['fact_id'] for f in facts['facts'] if f['field_key'] in excluded_keys}
        review['source_boundary']['withheld_readings'] = [f for f in facts['facts'] if f['fact_id'] in excluded_ids]
        facts['facts'] = [f for f in facts['facts'] if f['fact_id'] not in excluded_ids]
        for entity in facts['entities']:
            entity['evidence_fact_ids'] = [i for i in entity['evidence_fact_ids'] if i not in excluded_ids]
        facts.pop('project_metadata', None)
        bindings['bindings'] = [b for b in bindings['bindings'] if b['fact_id'] not in excluded_ids]
        review['source_boundary']['excluded_field_keys'] = sorted(excluded_keys)
    from .coordinate_bindings import add_coordinate_bindings
    add_coordinate_bindings(extracted, facts, bindings, review, profile, metadata)
    semantic_path = getattr(args, 'engineering_semantics', None)
    from .material_bindings import plan_material_bindings
    facts, bindings, review = plan_material_bindings(extracted, facts, bindings, review,
                                                    profile, _read_json(semantic_path) if semantic_path else None)
    mapped = map_structured_facts(facts, profile, bindings=bindings['bindings'], row_entities=bindings['row_entities'])
    from .material_bindings import reconcile_other_materials
    if reconcile_other_materials(facts, bindings, mapped):
        require_valid('structured_facts', facts)
        mapped = map_structured_facts(facts, profile, bindings=bindings['bindings'], row_entities=bindings['row_entities'])
    for material in review.get('material_resolution', []):
        if material['status'] != 'candidate_for_mapper':
            continue
        prefix = f"material.{material['category']}.{material['slot']}."
        candidates = [b for b in bindings['bindings'] if b['entity_id'] == material['parent_entity_id']
                      and b['fact_id'].startswith(prefix)]
        material['target_cells'] = [b['cell'] for b in candidates]
        written = {w['cell'] for w in mapped['writes']}
        if candidates and all(b['cell'] in written for b in candidates):
            material['status'] = 'mapped'
        else:
            material['status'] = 'policy_unconfirmed'
            material['issue_codes'] = sorted({i['code'] for i in mapped['review_issues']
                if any('/'+b['sheet']+'/'+b['cell'] in i.get('affected_paths', []) for b in candidates)})
    output = Path(args.output)
    from .cell_coverage import explain_cell_coverage
    review['cell_coverage'] = explain_cell_coverage(facts, bindings, review, profile, mapped)
    from .compliance_review import finalize_review
    finalize_review(facts, review, mapped)
    if notes_enabled:
        from .notes import (collect_notes, partition_material_note_furniture,
                            partition_empty_field_diagnostics, compact_allocation_notes)
        notes, furniture_diagnostics = partition_material_note_furniture(
            collect_notes(extracted, facts, review, mapped))
        review['notes_source_ledger'] = notes
        notes, field_diagnostics = partition_empty_field_diagnostics(notes)
        review['notes'] = compact_allocation_notes(notes)
        notes_path = getattr(args, 'source_review_notes', None)
        if notes_path:
            import hashlib
            from .source_review_notes import reviewed_notes
            extra = reviewed_notes(extracted, _read_json(notes_path))
            review['explicit_source_review_notes'] = {'sha256':hashlib.sha256(Path(notes_path).read_bytes()).hexdigest(),
                'mode':'local_review_not_provider_output', 'count':len(extra)}
            review['notes_source_ledger'] = extra + review['notes_source_ledger']
            review['notes'] = extra + review['notes']
        furniture_diagnostics.extend(field_diagnostics)
        if furniture_diagnostics:
            review.setdefault('parser_diagnostics_archive', []).extend(furniture_diagnostics)
        mapped = map_structured_facts(facts, profile, bindings=bindings['bindings'],
            row_entities=bindings['row_entities'], notes=review['notes'], note_sheet=args.sheet)
        review['notes_coverage'] = mapped['notes_coverage']
        assert {n['note_id'] for n in review['notes']} == {n['note_id'] for n in review['notes_coverage']}
    trace = {'schema_version':'1.0.0', 'entries':mapped['mapping_trace']}
    require_valid('mapping_trace', trace)
    annotations = [{**target, 'comment':item['type']+' / '+item['owner']+': '+item['question']}
        for item in review['review_items'] if item['owner'] != 'developer' or item['reason_code']=='written'
        for target in item['targets']
        if target['cell'] in profile['sheets'].get(target['sheet'], {}).get('allowed_write_cells', [])]
    from .apparatus_ledger_tables import apparatus_owner_annotations
    annotations.extend(apparatus_owner_annotations(review, trace['entries']))
    by_note = {n['note_id']: n for n in review.get('notes', []) if n.get('compacted_note_ids')}
    for placement in review.get('notes_coverage', []):
        n = by_note.get(placement['note_id'])
        if n and n['raw_text'] not in n['text']:
            annotations.append({**placement['targets'][0], 'comment': n['raw_text']})
    for schedule in review.get('semantic_mapping', {}).get('cabinet_schedule_reconciliations', []):
        mount = schedule.get('individual_mount')
        if not mount:
            continue
        owners = {e['entity_id'] for e in facts['entities'] if e['parent_entity_id'] == mount['parent']}
        for w in trace['entries']:
            if (w['entity_id'] in owners and w['field_key']=='equipment.mark' and w['value']==schedule['mark']):
                annotations.append({'sheet': w['sheet'], 'cell': w['cell'], 'comment':
                    'Место монтажа: опора '+mount['label']+'. Спецификация тома '+schedule['volume']+
                    '; источники: '+', '.join([*mount['refs'],*schedule['member_refs']])+'.'})
    result = export_workbook(args.template, output, profile, writes=mapped['writes'], annotations=annotations)
    import hashlib
    review['output_workbook'] = {'path':str(output.resolve()), 'sha256':hashlib.sha256(output.read_bytes()).hexdigest()}
    review['source_boundary']['generated_ordinal_cells'] = [w['sheet']+'!'+w['cell']
        for w in mapped['writes'] if w['field_key']=='project.export_ordinal']
    review['source_boundary']['metadata_value_cells'] = [w['sheet']+'!'+w['cell']
        for w in mapped['writes'] if w['field_key'] in {'project.object_code', 'commissioning.date'}]
    review['coverage_limitations'] = [
        'Основной маршрут: таблицы и текст. Новое распознавание схем/рисунков не выполняется.',
        'Использованы только сохранённые проверенные привязки. Материалы без родителя не распределены по опорам.',
        ('Отдельный столбец Примечания включён; прочее расширение материалов и ВЛ-6-10кВ не включены.'
         if notes_enabled else 'Расширение колонок и ВЛ-6-10кВ (этапы 6–7) не включены.')]
    review['template_verification'] = {'template_integrity':result['validation_report']['template_integrity'],
        'source_workbook_sha256':profile['source_workbook_sha256'],
        'blank_template_sha256':result['validation_report']['blank_template_sha256'],
        'output_workbook':review['output_workbook']}
    finalize_review(facts, review, mapped)
    no_review_workbook = bool(getattr(args, 'no_review_workbook', False))
    if not no_review_workbook:
        write_review_workbook(output.with_suffix('.review.xlsx'),review)
    validation = result['validation_report']
    validation['review_issues'] = mapped['review_issues']
    require_valid('validation_report', validation)
    for suffix,payload in [('facts.json',facts),('bindings.json',bindings),('review.json',review),
                           ('mapping_trace.json',trace),('validation_report.json',validation)]:
        _write_json(output.with_suffix('.'+suffix),payload)
    if refinement:
        _write_json(output.with_suffix('.refined_extracted_document.json'), extracted)
    if getattr(args, 'verify_numeric', False):
        _write_json(output.with_suffix('.numeric_verification.json'), review['numeric_verifications'])
    questions = ['# Вопросы по заполнению Excel', '',
                 f"Книга: {review['output_workbook']['path']}",
                 f"SHA256: {review['output_workbook']['sha256']}", '',
                 'Заполнены только подтверждённые значения. Пустая ячейка не означает ноль или отсутствие изделия.',
                 '', '## Привязка строк', '']
    questions.extend(f"- Строка {row['row']}: {row['description']} (`{row['entity_id']}`)." for row in review['rows'])
    questions.extend(['', '## На уточнение', ''])
    questions.extend(f"{index}. **{item['cells']}** — {item['question']} Источник: {item.get('sources',item.get('metadata_field'))}."
                     for index,item in enumerate(review['questions'],1))
    questions.extend(['', '## Ограничение текущей версии', '',
                      ('Пилот LLM-discovery: одна основная ВЛ-0,4кВ; неподтверждённые объекты и поля оставлены на проверку.'
                       if discovery_path else 'Legacy-профиль автозаполнения проверен только на ПД Хаванского.'),
                      'Общие спецификации сохранены в facts/review и не размножены по строкам опор.'])
    questions.extend(['', '## Граница обработки', '', *review['coverage_limitations']])
    with output.with_suffix('.questions.md').open('x',encoding='utf-8') as stream:
        stream.write('\n'.join(questions)+'\n')
    companion_suffixes = [suffix for suffix in suffixes
                          if suffix not in {'.xlsx', '.verification.json'}
                          and not (no_review_workbook and suffix == '.review.xlsx')]
    if refinement:
        companion_suffixes.append('.refined_extracted_document.json')
    if getattr(args, 'verify_numeric', False):
        companion_suffixes.append('.numeric_verification.json')
    from .completion_identity import completion_identity
    _write_json(output.with_suffix('.verification.json'), {
        'schema_version':'1.0.0', 'completion_identity':completion_identity(),
        'output_workbook':review['output_workbook'],
        'source_document_sha256':extracted['document']['sha256'],
        'blank_template_sha256':validation['blank_template_sha256'],
        'source_boundary':review['source_boundary'],
        'sidecar_sha256':{output.with_suffix(suffix).name:
            hashlib.sha256(output.with_suffix(suffix).read_bytes()).hexdigest() for suffix in companion_suffixes},
        'writes':len(mapped['writes']), 'template_integrity':validation['template_integrity'],
        'coverage_limitations':review['coverage_limitations']})
    print(json.dumps({'output':str(output),'writes':len(mapped['writes']),
                      'rows':len(review['rows']),'customer_questions':len(review['questions']),
                      'template_integrity':validation['template_integrity']},ensure_ascii=False))
    return 0


def _run_pipeline(args: argparse.Namespace) -> int:
    from .pipeline import PipelineError, run_pipeline
    try:
        if getattr(args, 'project', False):
            from .project_run import run_project
            result = run_project(args)
        elif getattr(args, 'project_replay_from', None):
            raise PipelineError('--project-replay-from requires --project')
        else:
            result = run_pipeline(args)
    except PipelineError as error:
        print(str(error), file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ai36-pdf")
    commands = parser.add_subparsers(dest="command", required=True)
    from .cable_pdf import complete_cable

    project = commands.add_parser('project-book', help='offline combined project workbook over verified sources')
    for key in ('pdf', 'profile', 'template', 'output'):
        project.add_argument('--'+key, required=True)
    for key in ('prepared', 'prepared-sha256', 'base', 'review'):
        project.add_argument('--'+key)
    def combined(args):
        from .project_book import project_book
        return project_book(args)
    project.set_defaults(handler=combined)

    cable = commands.add_parser("complete-cable", help="offline single-cable native PDF pilot")
    for option in ("pdf", "profile", "template", "sheet", "output"):
        cable.add_argument("--" + option, required=True)
    cable.add_argument("--replay", help="saved extract JSON; must match native PDF evidence")
    cable.set_defaults(handler=complete_cable)

    validate = commands.add_parser("validate", help="validate JSON Schema and semantic invariants")
    validate.add_argument("kind", choices=KINDS)
    validate.add_argument("input")
    validate.set_defaults(handler=_validate)

    extract = commands.add_parser("extract", help="extract page text and optional OCR blocks")
    extract.add_argument("input")
    extract.add_argument("--output", required=True)
    extract.add_argument("--render-dir")
    extract.add_argument("--dpi", type=int, default=150)
    extract.add_argument("--ocr", choices=("none", "paddle"), default="none")
    extract.add_argument("--limit", type=int, default=640)
    extract.add_argument(
        "--ocr-pages", type=_page_numbers,
        help="1-based pages to OCR; other pages report OCR_REQUIRED without being read",
    )
    extract.add_argument("--max-pages", type=_positive_int, default=4,
                         help="hard cap on OCR'd pages per run")
    extract.add_argument("--max-pixels", type=_positive_int, default=20_000_000,
                         help="skip rendering a page whose pixel area exceeds this")
    extract.add_argument("--checkpoint-dir",
                         help="directory for resumable per-page OCR evidence")
    extract.add_argument("--table-layouts", type=_load_layouts, default={},
                         help="JSON file mapping page numbers to explicit table grids")
    extract.set_defaults(handler=_extract)

    resolve = commands.add_parser("resolve", help="extract and resolve structured fact candidates")
    resolve.add_argument("input")
    resolve.add_argument("--output", required=True)
    resolve.add_argument("--sag-factor")
    resolve.add_argument("--metadata", help="local, hash-scoped project metadata JSON sidecar; no DB/API connection")
    resolve.set_defaults(handler=_resolve)

    profile = commands.add_parser("template-profile", help="derive a canonical blank workbook and profile")
    profile.add_argument("source")
    profile.add_argument("--blank", required=True)
    profile.add_argument("--output", required=True)
    profile.add_argument("--template-id", default="canonical-ai36-pdf-v2")
    profile.add_argument("--body-start-row", type=_positive_int, default=4,
                         help="first writable row; rows before it are preserved as headers")
    profile.add_argument('--parent-profile', help='registered source blank profile; preserve original template lineage')
    profile.add_argument('--notes-sheet', action='append', default=[],
                         help='append a registered Примечания column without shifting existing columns')
    profile.add_argument('--notes-layout', choices=['compact','source_rows'], default='compact',
                         help='source_rows puts each document-level source note on a readable Notes-only row')
    profile.add_argument('--notes-capacity', type=_positive_int, default=128,
                         help='registered document Notes-only row capacity')
    profile.add_argument('--sheet-body-start-rows', help='JSON object of explicit sheet-name to first body-row overrides')
    profile.add_argument('--other-materials-sheet', action='append', default=[],
                         help='append an explicit Прочее column in a new blank derivative; repeat for several sheets')
    profile.set_defaults(handler=_template_profile)

    export = commands.add_parser("export", help="map facts and write an approved blank template")
    export.add_argument("facts")
    export.add_argument("--profile", required=True)
    export.add_argument("--template", required=True)
    export.add_argument("--bindings", required=True)
    export.add_argument("--output", required=True)
    export.add_argument("--project-header-sheet",
                        help="explicit sheet for auto-binding resolved project header facts")
    export.add_argument("--project-header-row", type=_positive_int,
                        help="override the sheet profile's first writable project-header row")
    export.add_argument("--trace")
    export.add_argument("--validation")
    export.set_defaults(handler=_export)

    scope = commands.add_parser(
        "scope",
        help="resolve object type/view and voltage group against the delivered catalogs",
    )
    scope.add_argument("--object-types", required=True,
                       help="read-only 'Тип объекта' reference workbook")
    scope.add_argument("--voltage-groups",
                       help="read-only 'Группа напряжений' reference workbook")
    scope.add_argument("--object-type", required=True,
                       help="raw object type text as found in the document or workbook")
    scope.add_argument("--voltage-group", help="optional raw voltage-group name")
    scope.add_argument("--output", required=True)
    scope.set_defaults(handler=_scope)

    llm_suggest = commands.add_parser(
        "llm-suggest",
        help="send extracted text to OpenRouter for review-only suggestions",
    )
    llm_suggest.add_argument("input")
    llm_suggest.add_argument("--output", required=True)
    llm_suggest.set_defaults(handler=_llm_suggest)
    ingest = commands.add_parser("aisks-ingest", help="read one object's DB metadata, download one PD main PDF, extract and resolve")
    ingest.add_argument("--object-code", required=True)
    ingest.add_argument("--pd-id", help="required when the object has several PD documents")
    ingest.add_argument("--output", required=True, help="dedicated resumable ingest directory")
    ingest.add_argument("--env-file", default=".env", help="explicit local configuration file; process env wins")
    ingest.add_argument("--insecure", action="store_true", help="explicitly disable certificate verification for AIS HTTPS only")
    ingest.add_argument("--with-catalogs", action="store_true", help="requires SELECT on both object type and voltage group catalogs")
    ingest.add_argument("--db-limit", type=_positive_int, default=20)
    ingest.add_argument("--ocr", choices=("none", "paddle"), default="none")
    ingest.add_argument("--dpi", type=_positive_int, default=150)
    ingest.add_argument("--limit", type=_positive_int, default=640)
    ingest.add_argument("--ocr-pages", type=_page_numbers)
    ingest.add_argument("--max-pages", type=_positive_int, default=4)
    ingest.add_argument("--max-pixels", type=_positive_int, default=20_000_000)
    ingest.add_argument("--table-layouts", type=_load_layouts, default={})
    ingest.add_argument("--sag-factor")
    ingest.set_defaults(handler=_aisks_ingest)
    complete = commands.add_parser('complete', help='Havan pilot: confirmed-only automatic rows and Excel with customer questions')
    complete.add_argument('input', help='full extracted_document JSON')
    complete.add_argument('--require-notes', action='store_true', help='refuse templates without a registered Примечания column')
    complete.add_argument('--pdf-only', action='store_true', help='exclude AIS value facts from export; generated ordinals remain explicitly labelled')
    complete.add_argument('--metadata', help='local AIS project metadata sidecar; omit for a PDF-only local document (project identity then comes from the PDF hash, no object code is written)')
    complete.add_argument('--profile', required=True)
    complete.add_argument('--template', required=True)
    complete.add_argument('--sheet', required=True)
    complete.add_argument('--output', required=True)
    complete.add_argument('--discovery', help='validated source-bound LLM object discovery; mandatory outside legacy Havan pilot')
    complete.add_argument('--llm-suggestions', help='validated saved LLM suggestions; reused without a new provider call')
    complete.add_argument('--plan-bindings', help='explicit source/render/crop-bound visually verified associations')
    complete.add_argument('--standard-applications', help='validated saved standard-material application records; no new OCR or parent inference')
    complete.add_argument('--visual-corrections', help='explicit saved source-bound table header readings; raw extraction remains unchanged')
    complete.add_argument('--engineering-semantics', help='local source-scoped structured engineering LLM artifact; never bypasses mapper gates')
    complete.add_argument('--semantic-mapping', help='experimental source-quoted semantic mapping artifact; applied through the normal mapper')
    complete.add_argument('--source-review-notes', help='explicit separate local review of the source, Notes only')
    complete.add_argument('--refine-regions', help='explicit page/bbox_px regions to re-OCR locally with Tesseract after grid removal')
    complete.add_argument('--verify-numeric', action='store_true', help='bounded original-image numeric consensus checks; raw OCR is preserved')
    complete.add_argument('--no-review-workbook', action='store_true',
                          help='skip the auxiliary human-review .review.xlsx; JSON review, notes and validation are unchanged')
    complete.set_defaults(handler=_complete)
    semantic_map = commands.add_parser(
        'semantic-map',
        help='experimental source-quoted LLM mapping to profile fields; no workbook writes')
    semantic_map.add_argument('input', help='full extracted_document JSON')
    semantic_map.add_argument('--profile', required=True)
    semantic_map.add_argument('--sheet', default='ВЛ-0,4кВ')
    semantic_map.add_argument('--discovery', required=True,
                              help='validated source-bound discovery; supplies known support labels')
    semantic_map.add_argument('--output', required=True)
    semantic_map.add_argument('--response', help='saved JSON response for offline validation; no provider call')
    semantic_map.add_argument('--model', help='model id; must match OPENROUTER_MODEL for a live call')
    semantic_map.add_argument('--env-file', default='.env')
    semantic_map.add_argument('--checkpoint-dir')
    semantic_map.add_argument('--max-request-bytes', type=_positive_int, default=120000)
    semantic_mode = semantic_map.add_mutually_exclusive_group()
    semantic_mode.add_argument('--allow-external-llm', action='store_true',
                               help='authorize source-text transmission to the configured provider')
    semantic_mode.add_argument('--offline', action='store_true',
                               help='explicitly require --response and make no network call')
    semantic_map.set_defaults(handler=_semantic_map)
    discover = commands.add_parser(
        'discover',
        help='object discovery stage only: literal supports/line evidence, no workbook writes')
    discover.add_argument('input', help='full extracted_document JSON')
    discover.add_argument('--output', required=True)
    discover.add_argument('--model', help='model id; must match OPENROUTER_MODEL')
    discover.add_argument('--env-file', default='.env')
    discover.add_argument('--checkpoint-dir')
    discover.add_argument('--max-request-bytes', type=_positive_int, default=100000)
    discover.add_argument('--allow-external-llm', action='store_true',
                          help='authorize source-text transmission to the configured provider')
    discover.set_defaults(handler=_discover)
    run = commands.add_parser('run', help='resumable PDF/OCR → LLM → evidence-gated Excel pipeline')
    source = run.add_mutually_exclusive_group(required=True)
    source.add_argument('--extracted', help='reuse a complete extracted_document JSON')
    source.add_argument('--pdf', help='extract a local immutable PDF')
    source.add_argument('--object-code', help='download one PD from AIS KS first')
    run.add_argument('--require-notes', action='store_true', help='require the registered Notes representation contract')
    run.add_argument('--pdf-only', action='store_true', help='exclude AIS value facts from export; generated ordinals remain explicitly labelled')
    run.add_argument('--pd-id')
    run.add_argument('--metadata', help='optional hash-bound AIS sidecar; omit for local PDF-only execution')
    run.add_argument('--profile', required=True)
    run.add_argument('--template', required=True)
    target = run.add_mutually_exclusive_group(required=True)
    target.add_argument('--sheet', help='legacy single-sheet mode')
    target.add_argument('--project', action='store_true', help='discover and export all project sections from a local PDF')
    run.add_argument('--output', required=True, help='dedicated pipeline directory')
    run.add_argument('--resume', action='store_true', help='reuse only verified stage checkpoints')
    run.add_argument('--env-file', default='.env')
    run.add_argument('--insecure', action='store_true', help='AIS HTTPS only; explicit temporary certificate exception')
    run.add_argument('--with-catalogs', action='store_true')
    run.add_argument('--db-limit', type=_positive_int, default=20)
    run.add_argument('--dpi', type=_positive_int, default=150)
    run.add_argument('--limit', type=_positive_int, default=640)
    run.add_argument('--max-pixels', type=_positive_int, default=20_000_000)
    run.add_argument('--discovery', help='reuse validated LLM object discovery without repeating its paid requests')
    run.add_argument('--semantic-mapping', help='profile/document-bound mapping for --replay-llm')
    run.add_argument('--engineering-semantics', help='saved engineering artifact for --replay-llm')
    run.add_argument('--llm-suggestions', help='saved suggestions for --replay-llm')
    run.add_argument('--standard-applications', help='validated standard-material application records')
    run.add_argument('--no-review-workbook', action='store_true', help='omit auxiliary review workbook')
    run.add_argument('--refine-regions')
    run.add_argument('--ocr-cache', help='reuse complete OCR only after matching downloaded/local PDF SHA-256')
    run.add_argument('--table-cells-raster', action='store_true',
                     help='also read scanned ruled grids as cell evidence; costs seconds per scanned page')
    run.add_argument('--project-replay-from', help='offline project replay from a hash-verified project run directory')
    run.add_argument('--llm-provider', choices=('openrouter',),
                     help='explicit live route; OpenRouter only, no silent fallback')
    run.add_argument('--no-numeric-check', dest='verify_numeric', action='store_false', default=True)
    llm = run.add_mutually_exclusive_group(required=True)
    llm.add_argument('--allow-external-llm', action='store_true', help='authorize source-text transmission to OpenRouter')
    llm.add_argument('--without-llm', action='store_true', help='explicit offline mode; not a full LLM run')
    llm.add_argument('--replay-llm', action='store_true', help='no provider calls; use saved single-sheet inputs or --project-replay-from')
    run.set_defaults(handler=_run_pipeline)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == 'run':
        # Directory/checkpoint ownership is validated by the pipeline itself.
        return int(args.handler(args))
    if args.command == "aisks-ingest":
        from .aisks import AISError
        from .aisks_db import AISDatabaseError
        try:
            return int(args.handler(args))
        except (AISError, AISDatabaseError, ValueError) as error:
            print(str(error), file=sys.stderr)
            return 1
    outputs = []
    if args.command != "validate":
        outputs.append(Path(args.output).expanduser().resolve())
    if args.command == "template-profile":
        outputs.append(Path(args.blank).expanduser().resolve())
    if args.command == 'complete':
        outputs.extend(Path(args.output).expanduser().resolve().with_suffix('.'+suffix)
                       for suffix in ['facts.json','bindings.json','review.json','mapping_trace.json',
                                      'validation_report.json','questions.md'])
        if not getattr(args, 'no_review_workbook', False):
            outputs.append(Path(args.output).expanduser().resolve().with_suffix('.review.xlsx'))
        if args.refine_regions:
            outputs.append(Path(args.output).expanduser().resolve().with_suffix('.refined_extracted_document.json'))
        if args.verify_numeric:
            outputs.append(Path(args.output).expanduser().resolve().with_suffix('.numeric_verification.json'))
    if args.command == "export":
        outputs.extend(Path(value).expanduser().resolve() for value in (
            args.trace or str(Path(args.output).with_suffix(".mapping_trace.json")),
            args.validation or str(Path(args.output).with_suffix(".validation_report.json")),
        ))
    if len(outputs) != len(set(outputs)):
        raise ValueError("output paths must be distinct")
    for destination in outputs:
        if destination.exists():
            raise ValueError(f"output already exists; choose a new path: {destination}")
    return int(args.handler(args))
