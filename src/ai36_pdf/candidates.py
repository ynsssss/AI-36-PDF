"""Deterministic candidate extraction from page text/OCR blocks."""

from __future__ import annotations

import math
import re
from collections import defaultdict
from collections.abc import Callable
from dataclasses import replace
from typing import Any, Iterable, Mapping

from .contracts import Candidate, FactGroup, Provenance
from .rules import normalize_length, normalize_wire_mark, resolve_fact_group


_LENGTH_TOKEN_RE = re.compile(
    r"(?P<number>\d+(?:[.,]\d+)?)\s*(?P<unit>км|km|м|m)\b", re.IGNORECASE
)
_CONSTRUCTION_LENGTH_RE = re.compile(
    r"(?P<label>протяженн\w*|строительн\w+\s+длин\w*)[^=:\n]{0,100}(?:=|:)\s*"
    r"(?P<number>\d+(?:[.,]\d+)?)(?![\d.,]|\s*(?:км|km|м|m)\b)",
    re.IGNORECASE,
)
_CONDUCTOR_RE = re.compile(
    r"\bСИП\s*-?\s*\d+\s+\d+\s*[×хХxX*]\s*"
    r"(?:\(\s*1\s*[×хХxX*]\s*[\d.,]+\s*\)|[\d.,]+)",
    re.IGNORECASE,
)
_SUPPORT_RE = re.compile(r"\bопор\w*\s*(?:№|N|#)?\s*(?P<number>\d+)", re.IGNORECASE)
_COORDINATE_RE = re.compile(
    r"\b(?P<axis>[xy])\s*=\s*(?P<number>\d+(?:[.,]\d+)?)", re.IGNORECASE
)
_EQUIPMENT_TERMS = ("реклоузер", "рлнд", "опн", "предохранитель", "разъединитель")
_EQUIPMENT_NORMALIZED = {
    "реклоузер": "реклоузер",
    "рлнд": "РЛНД",
    "опн": "ОПН",
    "предохранитель": "предохранитель",
    "разъединитель": "разъединитель",
}
_ROUTE_LABEL = re.compile(r"протяженн|строительн\w*\s+длин|route\s+length", re.IGNORECASE)
_NOT_A_LENGTH = re.compile(
    r"демонтаж|габарит|расстояни|заземлит|охранн\w*\s+зон|землеотвод|площадь|ширина",
    re.IGNORECASE,
)


def _source_role(text: str) -> str:
    value = text.casefold()
    # An explicit plan marker is more specific than a nearby assignment
    # heading; this matters when two lengths occur on the same page.
    if "l=" in value or "план" in value or "координат" in value:
        return "working_plan"
    if "задани" in value or "ориентировоч" in value:
        return "assignment"
    if any(token in value for token in ("тэп", "ведомост", "строительн")):
        return "working_schedule"
    if "спецификац" in value:
        return "specification"
    return "document_text"


def _source_role_at(text: str, position: int) -> str:
    """Classify the nearest preceding label, not the whole page."""

    before = text[max(0, position - 100) : position]
    return _source_role(before)


def _page_spans(page: Mapping[str, Any]) -> list[dict[str, Any]]:
    native = page.get("native_text", {})
    if native.get("status") == "usable":
        blocks = native.get("blocks") or []
        if blocks:
            return [
                {
                    "text": str(block.get("text", "")),
                    "bbox_px": None,
                    "method": "direct_text",
                    "engine": "PyMuPDF",
                    "config": {},
                    "score": None,
                }
                for block in blocks
                if str(block.get("text", "")).strip()
            ]
        if str(native.get("text", "")).strip():
            return [
                {
                    "text": str(native["text"]),
                    "bbox_px": None,
                    "method": "direct_text",
                    "engine": "PyMuPDF",
                    "config": {},
                    "score": None,
                }
            ]

    ocr = page.get("ocr", {})
    if ocr.get("status") == "success":
        return [
            {
                "text": str(block.get("text", "")),
                "bbox_px": tuple(float(value) for value in block["bbox_px"]),
                "method": "ocr",
                "engine": ocr.get("engine"),
                "config": dict(ocr.get("config") or {}),
                "score": block.get("score"),
            }
            for block in ocr.get("blocks", [])
            if str(block.get("text", "")).strip()
        ]
    return []


def _provenance(
    document_sha256: str,
    page_number: int,
    page: Mapping[str, Any],
    span: Mapping[str, Any],
) -> Provenance:
    render = page.get("render", {})
    dpi = render.get("dpi")
    return Provenance(
        document_sha256=document_sha256,
        page=page_number,
        bbox_px=span.get("bbox_px"),
        method=str(span.get("method", "direct_text")),
        engine=span.get("engine"),
        config=dict(span.get("config") or {}),
        render_dpi=int(dpi) if dpi is not None else None,
    )


def _candidate(
    *,
    raw_value: Any,
    normalized_value: Any,
    unit: str | None,
    semantic_type: str,
    source_role: str,
    provenance: Provenance,
    score: Any,
) -> Candidate:
    return Candidate(
        raw_value=raw_value,
        normalized_value=normalized_value,
        unit=unit,
        semantic_type=semantic_type,
        source_role=source_role,
        provenance=(provenance,),
        ocr_confidence=float(score) if score is not None else None,
        context_confidence=0.0,
    )


def _local_context(text: str, start: int, end: int) -> str:
    return text[max(0, start - 120) : min(len(text), end + 120)]


def _length_field(text: str, position: int) -> str | None:
    before = re.split(r'[;\n]|(?<=[.!?])\s+', text[:position])[-1].casefold()
    # L= on a material roll/component describes that item, not the line route.
    if re.search(r'\b(?:лент\w*|труб\w*|гофр\w*|электрод\w*|полос\w*)\b', before):
        return None
    if any(word in before for word in ('демонтаж', 'габарит', 'расстояни', 'заземлит',
                                       'пролет')):
        return None
    if 'ориентировоч' in before or 'задани' in before:
        return 'length.assignment_km'
    if 'подвес' in before and 'провод' in before:
        return 'length.wire_km'
    if re.search(r'\bl\s*=|строительн\w*\s+длин|протяженн|route length', before):
        return 'length.route_km'
    # Prose construction, as in "проводом СИП-4 4х16 длиной 0.040 км". The
    # inflected noun sits directly before the number, which keeps a span length
    # ("длина пролета 40 м") from being read as the line length.
    if re.search(r'(?:^|[\s,;(\-–—])длин(?:ой|ою|ы|е|а)[\s,]*$', before):
        return 'length.route_km'
    return None


def _support_hint(text: str, position: int) -> str:
    matches = list(_SUPPORT_RE.finditer(text[:position]))
    if matches:
        return f"support:{matches[-1].group('number')}"
    return "support:unknown"


def extract_candidate_groups(extracted_document: Mapping[str, Any]) -> list[FactGroup]:
    """Extract candidate fact groups from usable native/OCR page spans."""

    document = extracted_document.get("document", {})
    document_sha256 = str(document.get("sha256", ""))
    grouped: dict[tuple[str, str | None], list[Candidate]] = defaultdict(list)

    def add(
        field_key: str,
        entity_hint: str | None,
        candidate: Candidate,
    ) -> None:
        grouped[(field_key, entity_hint)].append(candidate)

    for page in extracted_document.get("pages", []):
        page_number = int(page.get("page", 0))
        for span in _page_spans(page):
            text = str(span["text"])
            if not text.strip():
                continue
            provenance = _provenance(document_sha256, page_number, page, span)
            for match in _LENGTH_TOKEN_RE.finditer(text):
                field_key = _length_field(text, match.start())
                if field_key is None:
                    continue
                quantity = normalize_length(match.group(0))
                role = _source_role_at(text, match.start())
                add(
                    field_key,
                    "line:1",
                    _candidate(
                        raw_value=match.group(0),
                        normalized_value=str(quantity.value),
                        unit=quantity.unit,
                        semantic_type={"length.route_km": "route_length", "length.wire_km": "wire_length", "length.assignment_km": "assignment_length"}[field_key],
                        source_role=role,
                        provenance=provenance,
                        score=span.get("score"),
                    ),
                )

            for match in _CONSTRUCTION_LENGTH_RE.finditer(text):
                role = _source_role_at(text, match.start())
                add(
                    "length.unitless",
                    "line:1",
                    _candidate(
                        raw_value=match.group(0),
                        normalized_value=match.group("number"),
                        unit=None,
                        semantic_type="length_missing_unit",
                        source_role=role,
                        provenance=provenance,
                        score=span.get("score"),
                    ),
                )

            for match in _CONDUCTOR_RE.finditer(text):
                mark = normalize_wire_mark(match.group(0))
                role = _source_role_at(text, match.start())
                add(
                    "conductor.mark",
                    "line:1",
                    _candidate(
                        raw_value=match.group(0),
                        normalized_value=mark.normalized_mark,
                        unit=None,
                        semantic_type="conductor_mark",
                        source_role=role,
                        provenance=provenance,
                        score=span.get("score"),
                    ),
                )
                if mark.phase_conductor_count is not None:
                    add(
                        "conductor.phase_conductor_count",
                        "line:1",
                        _candidate(
                            raw_value=match.group(0),
                            normalized_value=mark.phase_conductor_count,
                            unit="count",
                            semantic_type="phase_conductor_count",
                            source_role=role,
                            provenance=provenance,
                            score=span.get("score"),
                        ),
                    )

            for match in _SUPPORT_RE.finditer(text):
                support_id = match.group("number")
                role = _source_role_at(text, match.start())
                add(
                    "support.local_id",
                    f"support:{support_id}",
                    _candidate(
                        raw_value=match.group(0),
                        normalized_value=support_id,
                        unit=None,
                        semantic_type="support_id",
                        source_role=role,
                        provenance=provenance,
                        score=span.get("score"),
                    ),
                )

            for match in _COORDINATE_RE.finditer(text):
                axis = match.group("axis").casefold()
                coordinate = match.group("number").replace(",", ".")
                role = _source_role_at(text, match.start())
                add(
                    f"geometry.source_{axis}",
                    _support_hint(text, match.start()),
                    _candidate(
                        raw_value=match.group(0),
                        normalized_value=coordinate,
                        unit=None,
                        semantic_type=f"source_coordinate_{axis}",
                        source_role=role,
                        provenance=provenance,
                        score=span.get("score"),
                    ),
                )

            lowered = text.casefold()
            for term in _EQUIPMENT_TERMS:
                for match in re.finditer(re.escape(term), lowered):
                    raw = text[match.start() : match.end()]
                    role = _source_role_at(text, match.start())
                    add(
                        "equipment.type",
                        f"equipment:{term}",
                        _candidate(
                            raw_value=raw,
                            normalized_value=_EQUIPMENT_NORMALIZED[term],
                            unit=None,
                            semantic_type="equipment_type",
                            source_role=role,
                            provenance=provenance,
                            score=span.get("score"),
                        ),
                    )

    return [
        resolve_fact_group(
            field_key=field_key,
            entity_hint=entity_hint,
            candidates=candidates,
            searched_source_ids=(),
        )
        for (field_key, entity_hint), candidates in sorted(grouped.items())
    ]


def _table_row_provenance(
    table: Mapping[str, Any],
    *,
    row_number: int,
    page_number: int,
    provenance_for: Callable[[int], Provenance],
) -> tuple[Provenance, ...]:
    """Attach source-block boxes for every cell used by a table candidate."""
    base = provenance_for(page_number)
    evidence: list[Provenance] = []
    raw_cells = table.get("raw_cells")
    if not isinstance(raw_cells, (list, tuple)):
        return (base,)

    for cell in raw_cells:
        if (
            not isinstance(cell, Mapping)
            or cell.get("row") != row_number
            or cell.get("key") not in {"name", "unit", "value"}
        ):
            continue
        block_indices = cell.get("block_indices")
        raw_blocks = cell.get("raw_blocks")
        if (
            not isinstance(block_indices, (list, tuple))
            or not isinstance(raw_blocks, (list, tuple))
            or len(block_indices) != len(raw_blocks)
        ):
            continue
        for block_index, block in zip(block_indices, raw_blocks):
            if type(block_index) is not int or not isinstance(block, Mapping):
                continue
            bbox = block.get("bbox_px")
            if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
                continue
            if any(not isinstance(value, (int, float)) or isinstance(value, bool)
                   for value in bbox):
                continue
            bbox_values = tuple(float(value) for value in bbox)
            if any(not math.isfinite(value) for value in bbox_values):
                continue
            config = dict(base.config)
            config.update({
                "table_id": str(table.get("table_id") or "unknown"),
                "table_row": row_number,
                "table_cell": str(cell["key"]),
                "block_index": block_index,
                "raw_block_text": str(block.get("text") or ""),
            })
            score = block.get("score")
            if (
                isinstance(score, (int, float))
                and not isinstance(score, bool)
                and math.isfinite(float(score))
            ):
                config["ocr_score"] = float(score)
            evidence.append(replace(
                base,
                bbox_px=bbox_values,
                config=config,
            ))
    return tuple(evidence) if evidence else (base,)


def _table_cell_candidate(
    *,
    raw_value: str,
    normalized_value: str,
    unit: str,
    semantic_type: str,
    source_role: str,
    provenance: tuple[Provenance, ...],
) -> Candidate:
    return Candidate(
        raw_value=raw_value,
        normalized_value=normalized_value,
        unit=unit,
        semantic_type=semantic_type,
        source_role=source_role,
        provenance=provenance,
        ocr_confidence=None,
        context_confidence=0.0,
    )


def extract_table_candidate_groups(
    extracted_document: Mapping[str, Any],
    *,
    provenance_for: Callable[[int], Provenance],
) -> list[FactGroup]:
    """Read labelled quantity cells out of reconstructed table rows.

    A reconstructed table joins a label, a unit and a value that OCR reported as
    separate blocks, which a token regex cannot match. Only a row that names a
    construction/route length contributes; other quantities are left alone. The
    result is still review-gated: one table row never confirms a length.
    """
    document = extracted_document.get("document", {})
    grouped: dict[tuple[str, str | None], list[Candidate]] = defaultdict(list)

    for page in extracted_document.get("pages", []):
        page_number = int(page.get("page", 0))
        for table in page.get("tables", []) or []:
            for row in table.get("logical_rows", []) or []:
                row_number = row.get("row")
                if not isinstance(row_number, int) or isinstance(row_number, bool):
                    row_number = -1
                values = row.get("values", {})
                name = str(values.get("name", "")).strip()
                raw_value = str(values.get("value", "")).strip()
                unit = str(values.get("unit", "")).strip()
                if not name or not raw_value:
                    continue
                if not _ROUTE_LABEL.search(name) or _NOT_A_LENGTH.search(name):
                    continue
                try:
                    quantity = normalize_length(f"{raw_value} {unit}" if unit else raw_value)
                except ValueError:
                    continue
                grouped[("length.route_km", "line:1")].append(
                    _table_cell_candidate(
                        raw_value=f"{name} = {raw_value} {unit}".strip(),
                        normalized_value=str(quantity.value),
                        unit=quantity.unit,
                        semantic_type="route_length",
                        source_role="working_schedule",
                        provenance=_table_row_provenance(
                            table,
                            row_number=row_number,
                            page_number=page_number,
                            provenance_for=provenance_for,
                        ),
                    )
                )

    return [
        resolve_fact_group(
            field_key=field_key,
            entity_hint=entity_hint,
            candidates=candidates,
            searched_source_ids=(),
        )
        for (field_key, entity_hint), candidates in sorted(grouped.items())
    ]


def merge_candidate_groups(extracted_document: Mapping[str, Any]) -> list[FactGroup]:
    """Combine free-text and reconstructed-table candidates per field.

    Both sources describe the same fact, so a field is resolved over the union
    of its candidates: a length read from a ТЭП table row and from a plan
    drawing becomes two independent readings of one value.
    """
    document_sha256 = str(extracted_document.get("document", {}).get("sha256", ""))

    pages_by_number = {int(page["page"]): page for page in extracted_document.get("pages", [])}

    def provenance_for(page_number: int) -> Provenance:
        page = pages_by_number.get(page_number, {})
        ocr = page.get("ocr", {})
        render_dpi = (page.get("render") or {}).get("dpi")
        return Provenance(
            document_sha256=document_sha256,
            page=page_number,
            bbox_px=None,
            method="ocr",
            engine=ocr.get("engine"),
            config=dict(ocr.get("config") or {}),
            render_dpi=int(render_dpi) if render_dpi is not None else None,
        )

    combined: dict[tuple[str, str | None], list[Candidate]] = defaultdict(list)
    searched: dict[tuple[str, str | None], list[str]] = defaultdict(list)
    groups = extract_candidate_groups(extracted_document)
    groups += extract_table_candidate_groups(extracted_document,
                                            provenance_for=provenance_for)
    for group in groups:
        key = (group.field_key, group.entity_hint)
        combined[key].extend(group.candidates)
        searched[key].extend(group.searched_source_ids)
    return [
        resolve_fact_group(
            field_key=field_key,
            entity_hint=entity_hint,
            candidates=candidates,
            searched_source_ids=tuple(dict.fromkeys(searched[(field_key, entity_hint)])),
        )
        for (field_key, entity_hint), candidates in sorted(combined.items())
    ]
