"""Evidence-based page labels for the PDF extraction pipeline.

Labels are multi-valued and carry the raw text block that caused each match.
They are hints for routing/review, not accepted engineering facts. A page with
no recognised marker stays unlabelled; page numbers and document order are
never used to infer its role.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping, Sequence
from typing import Any

# Common Latin lookalikes emitted by OCR in Russian technical drawings.
_LOOKALIKE_TRANSLATION = str.maketrans({
    "A": "А", "a": "а", "B": "В", "b": "в", "C": "С", "c": "с",
    "E": "Е", "e": "е", "H": "Н", "h": "н", "K": "К", "k": "к",
    "M": "М", "m": "м", "O": "О", "o": "о", "P": "Р", "p": "р",
    "T": "Т", "t": "т", "X": "Х", "x": "х", "Y": "У", "y": "у",
})


def _fold(text: str) -> str:
    """Normalize OCR text for matching without changing recorded evidence."""
    normalized = unicodedata.normalize("NFKC", text).translate(_LOOKALIKE_TRANSLATION)
    words = re.findall(r"[^\W_]+", normalized.casefold(), flags=re.UNICODE)
    return " ".join(words)


_RULES: tuple[tuple[str, tuple[str, ...], bool], ...] = (
    ("design_assignment", ("задание на проектирование",), False),
    ("explanatory_note", ("пояснительная записка",
                           "технологические и конструктивные решения"), False),
    ("technical_economic", ("технико экономическая характеристика",
                             "технико экономические показатели"), False),
    ("technical_indicators", ("протяженность объекта", "строительная длина"), False),
    ("strip_of_earth", ("проект полосы отвода",), False),
    ("route_plan", ("план трассы", "план сети", "схема трассы",
                     "план расположения опор"), False),
    ("coordinate_schedule", ("ведомость координат", "каталог координат",
                              "координаты опор"), False),
    ("support_schedule", ("ведомость опор", "таблица опор"), False),
    ("support_material_matrix", ("ведомость арматуры по опорам",
                                  "ведомость материалов по опорам",
                                  "спецификация опор"), False),
    ("support_type_reference", (
        "размерные данные применительно к опоре",
        # The Havan OCR splits this printed word across adjacent boxes as
        # "приме" + "енительно"; retain both raw boxes as evidence.
        "размерные данные приме енительно к опоре",
    ), False),
    ("support_type_specification", (
        "материалы для стойки",
    ), False),
    ("support_category_specification", (
        "спецификация материалов заземления опор",
        "промежуточная опора",
        "анкерная опора",
    ), True),
    ("specification", ("таблица 1 спецификация", "спецификация"), False),
    ("work_schedule", ("ведомость объемов работ", "наименование работ и затрат"), False),
    ("grounding", ("заземление опор", "заземляющие устройства",
                    "заземляющий проводник",
                    "спецификация материалов заземления опор"), False),
    ("legend", ("условные обозначения", "легенда"), False),
    ("executive_survey", ("исполнительная съемка",), False),
    ("electrical_diagram", ("однолинейная схема", "принципиальная схема",
                             "схема электрическая"), False),
)


def _as_evidence(
    text: Any,
    *,
    source: str,
    page: int,
    bbox_key: str | None = None,
    bbox: Any = None,
    block_index: int | None = None,
    engine: str | None = None,
    status: str | None = None,
) -> dict[str, Any] | None:
    raw = str(text or "").strip()
    if not raw:
        return None
    evidence: dict[str, Any] = {"page": page, "source": source, "text": raw}
    if bbox_key is not None and isinstance(bbox, Sequence) and not isinstance(bbox, (str, bytes)):
        if len(bbox) == 4:
            evidence[bbox_key] = list(bbox)
    if block_index is not None:
        evidence["block_index"] = block_index
    if engine:
        evidence["engine"] = engine
    if status:
        evidence["source_status"] = status
    return evidence


def _native_evidence(
    native_text: str | Mapping[str, Any],
    *,
    native_blocks: Sequence[Mapping[str, Any]],
    page: int,
    native_status: str | None,
) -> list[dict[str, Any]]:
    if isinstance(native_text, Mapping):
        native_status = native_status or native_text.get("status")
        native_blocks = native_blocks or native_text.get("blocks", ())
        raw_text = str(native_text.get("text", ""))
    else:
        raw_text = str(native_text or "")

    evidence = []
    for block_index, block in enumerate(native_blocks):
        item = _as_evidence(block.get("text"), source="native_text", page=page,
                            bbox_key="bbox_pt", bbox=block.get("bbox_pt"),
                            block_index=block_index, status=native_status)
        if item:
            evidence.append(item)
    if not evidence and raw_text.strip():
        item = _as_evidence(raw_text, source="native_text", page=page,
                            status=native_status)
        if item:
            evidence.append(item)
    return evidence


def _blocks_are_adjacent(first: Mapping[str, Any], second: Mapping[str, Any]) -> bool:
    """Accept OCR-split phrases only across neighboring, nearby text boxes."""
    first_index = first.get("block_index")
    second_index = second.get("block_index")
    if (isinstance(first_index, int) and isinstance(second_index, int)
            and second_index != first_index + 1):
        return False
    first_box = first.get("bbox_px") or first.get("bbox_pt")
    second_box = second.get("bbox_px") or second.get("bbox_pt")
    if not (isinstance(first_box, Sequence) and isinstance(second_box, Sequence)
            and len(first_box) == 4 and len(second_box) == 4):
        return False

    ax0, ay0, ax1, ay1 = map(float, first_box)
    bx0, by0, bx1, by1 = map(float, second_box)
    first_height = max(1.0, ay1 - ay0)
    second_height = max(1.0, by1 - by0)
    max_height = max(first_height, second_height)
    min_height = min(first_height, second_height)
    vertical_overlap = max(0.0, min(ay1, by1) - max(ay0, by0))
    horizontal_gap = max(0.0, max(ax0, bx0) - min(ax1, bx1))
    same_line = (vertical_overlap >= 0.25 * min_height
                 and horizontal_gap <= 8 * max_height)

    vertical_gap = max(0.0, max(ay0, by0) - min(ay1, by1))
    horizontal_overlap = max(0.0, min(ax1, bx1) - max(ax0, bx0))
    min_width = max(1.0, min(ax1 - ax0, bx1 - bx0))
    adjacent_lines = (vertical_gap <= 1.25 * max_height
                      and horizontal_overlap >= 0.2 * min_width)
    return same_line or adjacent_lines


def _matching_evidence(
    items: Sequence[dict[str, Any]],
    normalized_texts: Sequence[str],
    marker: str,
) -> list[dict[str, Any]]:
    """Find a marker within a block or a short spatially adjacent window."""
    normalized_marker = _fold(marker)
    marker_words = set(normalized_marker.split())
    matched = [
        item for item, text in zip(items, normalized_texts)
        if f" {normalized_marker} " in f" {text} "
    ]
    if matched:
        return matched

    # A few OCR tokens are split across neighboring boxes or lines. Never
    # concatenate an entire page: that can manufacture a heading from unrelated
    # mentions far apart on the sheet.
    for start in range(len(items)):
        for width in (2, 3):
            window = items[start:start + width]
            if len(window) != width:
                continue
            if not all(_blocks_are_adjacent(left, right)
                       for left, right in zip(window, window[1:])):
                continue
            joined = " ".join(normalized_texts[start:start + width])
            if f" {normalized_marker} " not in f" {joined} ":
                continue
            return [
                item for item, text in zip(window, normalized_texts[start:start + width])
                if marker_words.intersection(text.split())
            ]
    return []


def classify_page(
    page: int,
    blocks: Sequence[Mapping[str, Any]] = (),
    *,
    native_text: str | Mapping[str, Any] = "",
    native_blocks: Sequence[Mapping[str, Any]] = (),
    native_status: str | None = None,
    ocr_engine: str | None = None,
) -> list[dict[str, Any]]:
    """Return multi-label page types with the exact source blocks that matched."""
    sources = _native_evidence(native_text, native_blocks=native_blocks,
                               page=page, native_status=native_status)
    for block_index, block in enumerate(blocks):
        item = _as_evidence(block.get("text"), source="ocr", page=page,
                            bbox_key="bbox_px", bbox=block.get("bbox_px"),
                            block_index=block_index, engine=ocr_engine)
        if item:
            sources.append(item)

    source_groups: dict[str, list[dict[str, Any]]] = {}
    for item in sources:
        source_groups.setdefault(item["source"], []).append(item)
    normalized_groups = [
        (items, [_fold(item["text"]) for item in items])
        for items in source_groups.values()
    ]
    labels: list[dict[str, Any]] = []
    for label, markers, require_all in _RULES:
        matches: list[dict[str, Any]] = []
        matched_markers: list[str] = []
        for marker in markers:
            marker_matches: list[dict[str, Any]] = []
            for items, normalized_texts in normalized_groups:
                marker_matches.extend(_matching_evidence(items, normalized_texts, marker))
            if marker_matches:
                matched_markers.append(marker)
                for evidence in marker_matches:
                    if evidence not in matches:
                        matches.append(evidence)
        if matches and (not require_all or len(matched_markers) == len(markers)):
            labels.append({"label": label, "page": page,
                           "matched_markers": matched_markers,
                           "evidence": matches})
    return labels


def classify_pages(pages: Sequence[Mapping[str, Any]]) -> dict[int, list[dict[str, Any]]]:
    """Classify each supplied page.

    Entries use the page record shape emitted by :mod:`pdf_extract`; fixture
    entries may use ``blocks`` directly for OCR text.
    """
    result: dict[int, list[dict[str, Any]]] = {}
    for entry in pages:
        page = int(entry["page"])
        native = entry.get("native_text", "")
        native_blocks: Sequence[Mapping[str, Any]] = ()
        native_status = None
        if isinstance(native, Mapping):
            native_blocks = native.get("blocks", ())
            native_status = native.get("status")
        ocr = entry.get("ocr")
        if isinstance(ocr, Mapping):
            blocks = ocr.get("blocks", ())
            engine = ocr.get("engine")
        else:
            blocks = entry.get("blocks", ())
            engine = None
        result[page] = classify_page(
            page, blocks, native_text=native, native_blocks=native_blocks,
            native_status=native_status, ocr_engine=engine,
        )
    return result