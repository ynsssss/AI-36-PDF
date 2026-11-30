"""Convert assignment and ТЭХ readings into provenance-carrying fact groups."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import replace
from typing import Any, Mapping

from .contracts import Candidate, FactGroup, Provenance
from .project_header import extract_project_header_readings
from .rules import resolve_fact_group
from .tep_header import extract_tep_header


_SEMANTIC_TYPES = {
    "project.title": "project_identifier",
    "project.object_type": "object_type",
    "project.line_name": "line_name",
    "project.supply_point": "supply_point",
    "project.supply_chain": "supply_point",
    "project.voltage_level_kv": "voltage",
    "project.work_kind": "work_kind",
    "project.reliability_category": "reliability_category",
    "project.construction_kind": "construction_kind",
    "project.ice_district": "ice_district",
    "project.wind_district": "wind_district",
}


def _native_pages(extracted_document: Mapping[str, Any]) -> list[dict[str, Any]]:
    pages: list[dict[str, Any]] = []
    for page in extracted_document.get("pages", ()):
        native = page.get("native_text")
        if not isinstance(native, Mapping) or native.get("status") != "usable":
            continue
        text = native.get("text")
        if not isinstance(text, str) or not text.strip():
            text = "\n".join(
                str(block.get("text", ""))
                for block in native.get("blocks", ())
                if isinstance(block, Mapping)
            )
        if not text.strip():
            continue
        pages.append({
            "page": int(page["page"]),
            "text": text,
            "method": "direct_text",
            "engine": native.get("engine") or "PyMuPDF",
        })
    return pages


def _candidate(
    field_key: str,
    entry: Mapping[str, Any],
    *,
    document_sha256: str,
    page: Mapping[str, Any],
    default_source_role: str,
) -> Candidate:
    page_number = int(entry.get("page", page["page"]))
    ocr_value = page.get("ocr")
    ocr: Mapping[str, Any] = ocr_value if isinstance(ocr_value, Mapping) else {}
    render_value = page.get("render")
    render: Mapping[str, Any] = render_value if isinstance(render_value, Mapping) else {}
    method = str(entry.get("method") or default_source_role)
    engine = entry.get("engine") or ocr.get("engine") or "PyMuPDF"
    value_box = entry.get("value_bbox_px") or entry.get("bbox_px")
    if value_box is None:
        bbox = None
    else:
        if len(value_box) != 4:
            raise ValueError(f"header evidence bbox must contain four values: {value_box!r}")
        bbox = (float(value_box[0]), float(value_box[1]),
                float(value_box[2]), float(value_box[3]))
    config: dict[str, Any] = {
        "field_key": field_key,
        "source_role": entry.get("source_role", default_source_role),
    }
    if entry.get("bbox_px") is not None and entry.get("value_bbox_px") is not None:
        config["label_bbox_px"] = list(entry["bbox_px"])
        config["value_bbox_px"] = list(entry["value_bbox_px"])
    if ocr.get("config"):
        config["ocr_config"] = dict(ocr["config"])
    provenance = Provenance(
        document_sha256=document_sha256,
        page=page_number,
        bbox_px=bbox,
        method=method,
        engine=str(engine) if engine is not None else None,
        config=config,
        render_dpi=int(render["dpi"]) if render.get("dpi") is not None else None,
    )
    raw_value = entry.get("raw_value", entry.get("value"))
    normalized_value = entry.get("value")
    score = entry.get("ocr_confidence")
    return Candidate(
        raw_value=raw_value,
        normalized_value=normalized_value,
        unit=entry.get("unit"),
        semantic_type=_SEMANTIC_TYPES.get(field_key, "text"),
        source_role=str(entry.get("source_role") or default_source_role),
        provenance=(provenance,),
        ocr_confidence=float(score) if score is not None else None,
        context_confidence=None,
    )


def extract_header_fact_groups(
    extracted_document: Mapping[str, Any],
    *,
    project_entity_id: str | None = None,
) -> list[FactGroup]:
    """Read native assignment and OCR ТЭХ values into one resolved fact path.

    A disagreement is retained as an unresolved fact group. In particular, a
    higher-priority but single OCR reading does not overwrite a conflicting
    assignment value.
    """
    document = extracted_document.get("document", {})
    document_sha256 = str(document.get("sha256", ""))
    if len(document_sha256) != 64:
        raise ValueError("header extraction requires the source document SHA-256")
    entity_id = project_entity_id or f"project:doc:{document_sha256}"
    pages_by_number = {
        int(page["page"]): page
        for page in extracted_document.get("pages", ())
        if isinstance(page, Mapping) and page.get("page") is not None
    }
    candidates: dict[str, list[Candidate]] = defaultdict(list)
    searched: dict[str, set[str]] = defaultdict(set)

    native_pages = _native_pages(extracted_document)
    for entry_field, entry in extract_project_header_readings(native_pages):
        source_page = pages_by_number.get(int(entry["page"]), {"page": entry["page"]})
        candidates[entry_field].append(
            _candidate(
                entry_field,
                entry,
                document_sha256=document_sha256,
                page=source_page,
                default_source_role="assignment",
            )
        )
        searched[entry_field].add(f"page:{entry['page']}:{entry['source_role']}")

    for page_number, page in sorted(pages_by_number.items()):
        ocr = page.get("ocr")
        if not isinstance(ocr, Mapping) or ocr.get("status") != "success":
            continue
        blocks = ocr.get("blocks") or ()
        for entry_field, entry in extract_tep_header(blocks, page=page_number).items():
            candidates[entry_field].append(
                _candidate(
                    entry_field,
                    entry,
                    document_sha256=document_sha256,
                    page=page,
                    default_source_role="working_schedule",
                )
            )
            searched[entry_field].add(f"page:{page_number}:tep")

    groups: list[FactGroup] = []
    for field_key, field_candidates in sorted(candidates.items()):
        group = resolve_fact_group(
            field_key=field_key,
            entity_hint=entity_id,
            candidates=field_candidates,
            searched_source_ids=sorted(searched[field_key]),
            rule_id="project_header.assignment_tep_precedence.v1",
        )
        if group.resolution_status == "selected" and not any(
            candidate.source_role in {"assignment", "working_schedule"}
            for candidate in field_candidates
        ):
            group = replace(group, resolution_status="review_required", selected_candidate_index=None)
        groups.append(group)
    return groups
