"""Contextual mapping from structured facts to exact Excel targets."""

from __future__ import annotations

import re
from collections import Counter
from typing import Any, Iterable, Mapping

from .decision_rules import decision_context_for_document
from .metadata import coordinate_metadata_authorizes_geometry


_COORDINATE_RE = re.compile(r"^(?P<column>[A-Za-z]{1,3})(?P<row>\d+)$")
_WRITEABLE_STATUSES = {"selected", "present", "derived"}
_OBJECT_HEADER = "характеристики строящегося/реконструируемого объекта"
_EXISTING_HEADER = "характеристики существующего объекта"
_APPROVED_HEADERS = {
    "object.view": {"вид объекта"},
    "object.type": {"тип объекта"},
    "project.work_kind": {"вид объекта"},
    "project.object_type": {"тип объекта"},
    "project.full_title": {"наименование проекта"},
    "project.export_ordinal": {"№"},
    "project.department": {"подразделение"},
    "project.object_code": {"код объекта"},
    "project.technical_solutions": {"технические решения в полном объеме (строительно-монтажные работы)"},
    "project.supply_chain": {f"{_EXISTING_HEADER} / центр питания"},
    "support.other_materials": {"прочее"},
    "line.name": {f"{_OBJECT_HEADER} / наименование"},
    "line.kind": {"объект", f"{_OBJECT_HEADER} / объект"},
    "line.existing_kind": {"объект", f"{_EXISTING_HEADER} / объект"},
    "line.existing_voltage_kv": {f"{_EXISTING_HEADER} / уровень напряжения, кв"},
    "line.route_description": {f"{_OBJECT_HEADER} / наименование"},
    "conductor.kind": {f"{_OBJECT_HEADER} / объект"},
    "line.nominal_voltage_kv": {f"{_OBJECT_HEADER} / уровень напряжения, кв"},
    "support.object_kind": {f"{_OBJECT_HEADER} / объект"},
    "support.existing_kind": {"объект", f"{_EXISTING_HEADER} / объект"},
    "support.drawing_label": {f"{_OBJECT_HEADER} / наименование"},
    "support.plan_mark": {f"{_OBJECT_HEADER} / марка"},
    "support.object_count": {f"{_OBJECT_HEADER} / кол-во объектов",
                             f"{_OBJECT_HEADER} / количество объектов / количество объектов"},
    "support.pole_count": {f"{_OBJECT_HEADER} / количество стоек"},
    "support.pole_mark": {f"{_OBJECT_HEADER} / марка стойки"},
    "support.kind": {f"{_OBJECT_HEADER} / тип опоры"},
    "support.type": {"опора / тип опоры", f"{_OBJECT_HEADER} / тип опоры"},
    "support.anchor_required": {f"{_OBJECT_HEADER} / анкерная?"},
    "equipment.kind": {f"{_OBJECT_HEADER} / объект"},
    "equipment.name": {f"{_OBJECT_HEADER} / наименование"},
    "equipment.mark": {f"{_OBJECT_HEADER} / марка"},
    "equipment.quantity": {f"{_OBJECT_HEADER} / кол-во объектов",
                           f"{_OBJECT_HEADER} / количество объектов / количество объектов"},
    "equipment.wire_length_km": {f"{_OBJECT_HEADER} / протяженность провода, км"},
    "project.voltage_level_kv": {f"{_EXISTING_HEADER} / уровень напряжения, кв"},
    "length.route_km": {"линия / протяженность по трассе, км", f"{_OBJECT_HEADER} / протяженность по трассе, км"},
    "length.wire_km": {f"{_OBJECT_HEADER} / протяженность провода, км"},
    "conductor.mark": {"провод / марка", f"{_OBJECT_HEADER} / марка"},
    # These are literal header aliases from the registered templates, not axis inference.
    "geometry.source_x": {f"{_OBJECT_HEADER} / корордината x", f"{_OBJECT_HEADER} / х корордината / х корордината"},
    "geometry.source_y": {f"{_OBJECT_HEADER} / координата y", f"{_OBJECT_HEADER} / у координата / у координата"},
    "project.branch": {"филиал-балансодержатель"},
    "project.line_name": {"линия / наименование", f"{_OBJECT_HEADER} / наименование"},
    "project.construction_kind": {"вид работ", f"{_OBJECT_HEADER} / вид работ"},
    "project.ice_district": {"район по гололеду", f"{_EXISTING_HEADER} / район по гололеду", f"{_OBJECT_HEADER} / район по гололеду"},
    "project.wind_district": {"район по ветру", f"{_EXISTING_HEADER} / район по ветру", f"{_OBJECT_HEADER} / район по ветру"},
    # The ВЛ-6-10кВ sheet carries separate climate districts for the
    # reconstructed object (AV/AW); they never alias the existing-object L/M.
    "project.ice_district_new": {f"{_OBJECT_HEADER} / район по гололеду"},
    "project.wind_district_new": {f"{_OBJECT_HEADER} / район по ветру"},
}


def _normalized_header(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip().casefold().replace("ё", "е")


def _issue(code: str, message: str, *, binding: Mapping[str, Any], fact: Mapping[str, Any] | None = None) -> dict[str, Any]:
    affected = []
    if fact is not None and fact.get("fact_id"):
        affected.append(f"/facts/{fact['fact_id']}")
    if binding.get("sheet") and binding.get("cell"):
        affected.append(f"/{binding['sheet']}/{binding['cell']}")
    return {
        "code": code,
        "severity": "warning",
        "status": "open",
        "message": message,
        "affected_paths": affected,
    }


def _geometry_errors(structured_facts: Mapping[str, Any]) -> list[tuple[str, str]]:
    metadata = structured_facts.get("project_metadata")
    metadata = metadata if isinstance(metadata, Mapping) else {}
    coordinates = metadata.get("coordinates", {})
    coordinates = coordinates if isinstance(coordinates, Mapping) else {}
    document = structured_facts.get("document")
    document_hash = document.get("sha256") if isinstance(document, Mapping) else None
    metadata_document_hash = metadata.get("source_document_sha256")
    hashes = (document_hash, metadata_document_hash, metadata.get("source_metadata_sha256"))
    has_identity = all(
        isinstance(metadata.get(key), str) and metadata[key].strip()
        for key in ("source_system", "source_record_id", "object_id", "pd_id")
    )
    errors: list[tuple[str, str]] = []
    if not has_identity or not all(isinstance(value, str) and re.fullmatch(r"[a-f0-9]{64}", value) for value in hashes):
        errors.append((
            "GEOMETRY_METADATA_PROVENANCE_NOT_CONFIRMED",
            "geometry remains blank until project metadata identity and document/sidecar hashes are present",
        ))
    elif metadata_document_hash != document_hash:
        errors.append((
            "GEOMETRY_METADATA_DOCUMENT_MISMATCH",
            "project coordinate metadata is tied to a different source document",
        ))
    crs, zone = coordinates.get("crs"), coordinates.get("zone")
    if crs not in {"МСК-16", "WGS-84"}:
        errors.append((
            "GEOMETRY_CRS_NOT_CONFIRMED",
            "geometry remains blank until project CRS is explicitly set to МСК-16 or WGS-84",
        ))
    if coordinates.get("axis_order") != "XY":
        errors.append((
            "GEOMETRY_AXIS_ORDER_NOT_CONFIRMED",
            "geometry remains blank unless metadata explicitly authorizes XY; axes are never swapped automatically",
        ))
    if crs == "МСК-16" and not (isinstance(zone, str) and zone.strip()):
        errors.append((
            "GEOMETRY_ZONE_NOT_CONFIRMED",
            "geometry remains blank until the МСК-16 zone is explicitly provided",
        ))
    if crs == "WGS-84" and zone is not None:
        errors.append(("GEOMETRY_ZONE_INVALID", "WGS-84 metadata must not carry an МСК-16 zone"))
    return errors


def map_structured_facts(
    structured_facts: Mapping[str, Any],
    profile: Mapping[str, Any],
    *,
    bindings: Iterable[Mapping[str, Any]],
    row_entities: Mapping[str, Mapping[str | int, str]] | None = None,
    notes: Iterable[Mapping[str, Any]] | None = None,
    note_sheet: str | None = None,
) -> dict[str, Any]:
    """Produce safe writes and an auditable trace.

    The binding is intentionally explicit; support writes additionally require
    a matching row-entity map. This stage does not infer rows or swap axes.
    Facts that are unresolved,
    conflicting, missing, or provenance-free are reported and left blank.
    """

    facts = structured_facts.get("facts", [])
    facts_by_id = {
        fact.get("fact_id"): fact
        for fact in facts
        if isinstance(fact, Mapping) and fact.get("fact_id")
    }
    entities_by_id = {
        item.get("entity_id"): item
        for item in structured_facts.get("entities", ())
        if isinstance(item, Mapping) and item.get("entity_id")
    }
    allowed_by_sheet = {
        name: set(sheet.get("allowed_write_cells", ()))
        for name, sheet in profile.get("sheets", {}).items()
    }
    geometry_errors = _geometry_errors(structured_facts)
    evidence_pages = sorted({
        item["page"] for fact in facts_by_id.values() for item in fact.get("provenance", ())
        if isinstance(item, Mapping) and isinstance(item.get("page"), int)
    })
    current_context = decision_context_for_document(
        str(structured_facts.get("document", {}).get("sha256", "")), evidence_pages=evidence_pages,
    )
    current_decisions = current_context["applied_customer_decisions"]
    current_ids = {decision['decision_id'] for decision in current_decisions}
    # Cached decisions are provenance, never an additional executable policy.
    # Only the effective register can establish document/page applicability.
    decisions = current_decisions
    binding_list = [dict(binding) for binding in bindings]
    target_counts = Counter((binding.get("sheet"), binding.get("cell")) for binding in binding_list)
    review_issues = [dict(issue) for issue in structured_facts.get("review_issues", [])]
    writes: list[dict[str, Any]] = []
    trace: list[dict[str, Any]] = []

    for binding_dict in binding_list:
        fact_id = binding_dict.get("fact_id")
        fact = facts_by_id.get(fact_id)
        target = (binding_dict.get("sheet"), binding_dict.get("cell"))
        if target_counts[target] > 1:
            review_issues.append(_issue(
                "DUPLICATE_TARGET_CELL",
                f"target cell {target[0]}!{target[1]} has multiple bindings and remains blank",
                binding=binding_dict,
                fact=fact,
            ))
            continue
        if fact is None:
            review_issues.append(
                _issue(
                    "FACT_NOT_FOUND",
                    f"fact {fact_id!r} is not present in structured facts",
                    binding=binding_dict,
                )
            )
            continue

        status = fact.get("status")
        if status not in _WRITEABLE_STATUSES:
            review_issues.append(
                _issue(
                    "FACT_NOT_WRITEABLE",
                    f"fact {fact_id!r} has status {status!r} and remains blank",
                    binding=binding_dict,
                    fact=fact,
                )
            )
            continue
        value = fact.get("normalized_value")
        if value is None:
            review_issues.append(
                _issue(
                    "FACT_EMPTY_VALUE",
                    f"fact {fact_id!r} has no normalized value",
                    binding=binding_dict,
                    fact=fact,
                )
            )
            continue
        provenance = fact.get("provenance") or fact.get("provenance_ids")
        if not provenance:
            review_issues.append(
                _issue(
                    "FACT_MISSING_PROVENANCE",
                    f"fact {fact_id!r} has a value but no provenance",
                    binding=binding_dict,
                    fact=fact,
                )
            )
            continue

        fact_entity_id = fact.get("entity_id")
        binding_entity_id = binding_dict.get("entity_id")
        if not fact_entity_id or binding_entity_id != fact_entity_id:
            review_issues.append(
                _issue(
                    "FACT_ENTITY_MISMATCH",
                    f"binding entity {binding_entity_id!r} does not match fact entity {fact_entity_id!r}",
                    binding=binding_dict,
                    fact=fact,
                )
            )
            continue

        fact_pages: set[int] = set()
        for item in provenance:
            if not isinstance(item, Mapping):
                continue
            page_number = item.get("page")
            if isinstance(page_number, int):
                fact_pages.add(page_number)
        decision_blocked = False
        fact_field_key = str(fact.get("field_key") or "")
        for decision in decisions:
            if not isinstance(decision, Mapping):
                continue
            decision_pages = set(decision.get("applicable_pages") or ())
            is_global = decision.get("scope", {}).get("applies_to") == "all_projects"
            matched_pages = sorted(
                page for page in fact_pages if page in decision_pages
            ) if decision_pages else []
            if not is_global and not matched_pages:
                continue
            for rule in decision.get("rules", ()):
                if not isinstance(rule, Mapping) or rule.get("outcome") != "open":
                    continue
                release_condition = rule.get("release_condition")
                if release_condition == "valid_project_coordinate_metadata":
                    metadata_value = structured_facts.get("project_metadata")
                    coordinates_value = (
                        metadata_value.get("coordinates", {})
                        if isinstance(metadata_value, Mapping) else {}
                    )
                    if isinstance(coordinates_value, Mapping) and coordinate_metadata_authorizes_geometry(coordinates_value):
                        continue
                exact_fields = set(rule.get("field_keys") or ())
                prefixes = tuple(rule.get("field_key_prefixes") or ())
                if not exact_fields and not prefixes:
                    continue
                if fact_field_key not in exact_fields and not fact_field_key.startswith(prefixes):
                    continue
                from .decision_rules import material_gate_release
                if material_gate_release(str(structured_facts.get('document', {}).get('sha256', '')),
                                         rule.get('rule_id'), fact, facts_by_id.values()):
                    continue
                issue_pages = matched_pages or [None]
                for issue_page in issue_pages:
                    issue = _issue(
                        "CUSTOMER_DECISION_OPEN_GATE",
                        str(rule.get("statement") or "customer decision remains open"),
                        binding=binding_dict,
                        fact=fact,
                    )
                    issue["decision_id"] = decision.get("decision_id")
                    issue["rule_id"] = rule.get("rule_id")
                    if issue_page is not None:
                        issue["page"] = issue_page
                    review_issues.append(issue)
                decision_blocked = True
        field_key = fact.get("field_key")
        if field_key == "commissioning.date":
            review_issues.append(
                _issue(
                    "COMMISSIONING_DATE_TARGET_UNCONFIRMED",
                    "AIS metadata date is retained for review but cannot be written until its exact workbook target semantics and serialization are approved",
                    binding=binding_dict,
                    fact=fact,
                )
            )
            continue
        if isinstance(field_key, str) and field_key.startswith("geometry.") and geometry_errors:
            review_issues.extend(
                _issue(code, message, binding=binding_dict, fact=fact)
                for code, message in geometry_errors
            )
            continue

        if isinstance(field_key, str) and field_key.startswith("grounding."):
            review_issues.append(
                _issue(
                    "GROUNDING_RULE_UNRESOLVED",
                    "grounding values stay blank until the material, target unit, support scope, and application rule are confirmed",
                    binding=binding_dict,
                    fact=fact,
                )
            )
            continue

        if decision_blocked:
            continue

        sheet_name = binding_dict.get("sheet")
        coordinate = binding_dict.get("cell")
        sheet_profile = profile.get("sheets", {}).get(sheet_name)
        allowed = allowed_by_sheet.get(sheet_name, set())
        if not isinstance(sheet_name, str) or not sheet_profile:
            review_issues.append(
                _issue(
                    "UNKNOWN_TARGET_SHEET",
                    f"target sheet {sheet_name!r} is not registered in the template profile",
                    binding=binding_dict,
                    fact=fact,
                )
            )
            continue
        if not isinstance(coordinate, str) or coordinate not in allowed:
            review_issues.append(
                _issue(
                    "TARGET_CELL_FORBIDDEN",
                    f"target cell {sheet_name}!{coordinate} is not an allowed body cell",
                    binding=binding_dict,
                    fact=fact,
                )
            )
            continue
        match = _COORDINATE_RE.match(coordinate)
        if not match:
            review_issues.append(
                _issue(
                    "INVALID_TARGET_CELL",
                    f"target cell {coordinate!r} is not a valid A1 coordinate",
                    binding=binding_dict,
                    fact=fact,
                )
            )
            continue
        row = binding_dict.get("row")
        if row is not None and int(row) != int(match.group("row")):
            review_issues.append(
                _issue(
                    "TARGET_ROW_MISMATCH",
                    f"binding row {row!r} disagrees with cell {coordinate!r}",
                    binding=binding_dict,
                    fact=fact,
                )
            )
            continue

        row_number = int(match.group("row"))
        entity_record = entities_by_id.get(fact_entity_id)
        is_support_entity = (
            (isinstance(entity_record, Mapping) and entity_record.get("entity_type") == "support")
            or (isinstance(fact_entity_id, str) and fact_entity_id.startswith("support:"))
        )
        row_entity_id = None
        if is_support_entity:
            if binding_dict.get("row_role") != "support":
                review_issues.append(
                    _issue(
                        "ROW_ROLE_MISMATCH",
                        "support facts may only target a row explicitly marked with row_role='support'",
                        binding=binding_dict,
                        fact=fact,
                    )
                )
                continue
            sheet_rows = (row_entities or {}).get(str(sheet_name), {})
            row_entity_id = sheet_rows.get(str(row_number), sheet_rows.get(row_number))
            if row_entity_id is None:
                review_issues.append(
                    _issue(
                        "ROW_ENTITY_UNRESOLVED",
                        f"no row-entity mapping identifies {sheet_name!r} row {row_number}",
                        binding=binding_dict,
                        fact=fact,
                    )
                )
                continue
            if row_entity_id != fact_entity_id:
                review_issues.append(
                    _issue(
                        "ROW_ENTITY_MISMATCH",
                        f"row {row_number} is mapped to {row_entity_id!r}, not fact entity {fact_entity_id!r}",
                        binding=binding_dict,
                        fact=fact,
                    )
                )
                continue

        column = match.group("column").upper()
        header_paths = sheet_profile.get("header_paths", {})
        actual_header = header_paths.get(column) if isinstance(header_paths, Mapping) else None
        declared_header = binding_dict.get("semantic_header_path")
        normalized_actual = _normalized_header(actual_header)
        normalized_declared = _normalized_header(declared_header)
        expected_headers = _APPROVED_HEADERS.get(str(field_key))
        if str(field_key).startswith("cable."):
            from .cable_kl import HEADERS, VOLTAGES
            if sheet_name in VOLTAGES and field_key in HEADERS:
                expected_headers = {_normalized_header(HEADERS[field_key])}
        if str(field_key).startswith('material.'):
            from .material_bindings import material_target, canonical_material_unit, positive_piece_count
            if str(field_key).endswith('.quantity') and (
                    canonical_material_unit(fact.get('unit')) != 'шт' or not positive_piece_count(value)):
                review_issues.append(_issue('INVALID_MATERIAL_PIECE_COUNT',
                    'Registered material count slots require a positive integer piece quantity',
                    binding=binding_dict, fact=fact))
                continue
            target = material_target(field_key, sheet_profile)
            if target is not None:
                if column != target[0]:
                    review_issues.append(_issue('MATERIAL_SLOT_TARGET_MISMATCH',
                        'Material category/slot does not match the registered target column',
                        binding=binding_dict, fact=fact))
                    continue
                expected_headers = {_normalized_header(target[1])}
        if expected_headers is None:
            review_issues.append(
                _issue(
                    "FIELD_TARGET_POLICY_MISSING",
                    f"no approved semantic target is registered for field {field_key!r}",
                    binding=binding_dict,
                    fact=fact,
                )
            )
            continue
        if (
            not normalized_actual
            or not normalized_declared
            or normalized_declared not in normalized_actual
            or normalized_actual not in expected_headers
        ):
            review_issues.append(
                _issue(
                    "TARGET_HEADER_MISMATCH",
                    f"semantic target {declared_header!r} does not match registered header {actual_header!r} for field {field_key!r}",
                    binding=binding_dict,
                    fact=fact,
                )
            )
            continue

        write = {
            "fact_id": fact_id,
            "entity_id": binding_entity_id,
            "row_entity_id": row_entity_id,
            "row": int(match.group("row")),
            "row_role": binding_dict.get("row_role", "body"),
            "field_key": fact.get("field_key"),
            "sheet": sheet_name,
            "cell": coordinate,
            "semantic_header_path": binding_dict.get("semantic_header_path"),
            "value": value,
        }
        writes.append(write)
        trace_entry = {
            **write,
            "raw_value": fact.get("raw_value"),
            "normalized_value": value,
            "unit": fact.get("unit"),
            "source_role": fact.get("source_role"),
            "provenance": provenance,
            "derivation_id": fact.get("derivation_id"),
        }
        if isinstance(field_key, str) and field_key.startswith("geometry."):
            metadata_info = structured_facts["project_metadata"]
            coordinates = metadata_info["coordinates"]
            trace_entry["coordinate_reference"] = {
                "crs": coordinates["crs"],
                "axis_order": coordinates["axis_order"],
                "zone": coordinates.get("zone"),
                "source_system": metadata_info["source_system"],
                "source_record_id": metadata_info["source_record_id"],
                "object_id": metadata_info["object_id"],
                "pd_id": metadata_info["pd_id"],
                "source_document_sha256": metadata_info["source_document_sha256"],
                "source_metadata_sha256": metadata_info["source_metadata_sha256"],
            }
        trace.append(trace_entry)

    material_pairs = {}
    for write in writes:
        match = re.fullmatch(r'(material\.\w+\.[1-9]\d*)\.(mark|quantity)', str(write['field_key']))
        if match:
            key = (write['sheet'], write['row'], write['entity_id'], match[1])
            material_pairs.setdefault(key, set()).add(match[2])
    incomplete = {key for key, fields in material_pairs.items() if fields != {'mark', 'quantity'}}
    rejected_ids = set()
    for write in writes:
        prefix = str(write['field_key']).rsplit('.', 1)[0]
        if (write['sheet'], write['row'], write['entity_id'], prefix) in incomplete:
            rejected_ids.add(write['fact_id'])
            review_issues.append(_issue('INCOMPLETE_MATERIAL_SLOT',
                'Material mark and quantity must pass mapping together', binding=write,
                fact=facts_by_id[write['fact_id']]))
    writes = [write for write in writes if write['fact_id'] not in rejected_ids]
    trace = [entry for entry in trace if entry['fact_id'] not in rejected_ids]
    note_coverage = None
    if notes is not None:
        from .note_mapping import map_note_representations
        representation = map_note_representations(structured_facts, profile, notes,
            sheet=note_sheet, row_entities=row_entities,
            occupied={(w["sheet"], w["cell"]) for w in writes}, engineering_writes=writes)
        writes.extend(representation["writes"])
        trace.extend(representation["mapping_trace"])
        note_coverage = representation["notes_coverage"]
    return {
        **({"notes_coverage": note_coverage} if note_coverage is not None else {}),
        "writes": writes,
        "mapping_trace": trace,
        "review_issues": review_issues,
        "applied_customer_decision_ids": sorted(current_ids),
    }
