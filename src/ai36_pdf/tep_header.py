"""Header fields from the technical-and-economic characteristic (ТЭХ) table.

The ТЭХ is a two-column table read from OCR blocks: a label in the left column
and its value in the right column. OCR splits a row across blocks and corrupts
Cyrillic letters that look like Latin ones, so the row is found geometrically —
the label's row band must contain a block further to the right — and labels are
matched after folding the Latin look-alikes back.

Only labels with a value on their own band produce an entry. A label whose row
has nothing to its right ('Категория электроснабжения' on the real page) is
dropped rather than borrowing the neighbouring row's value.

The ТЭХ is the second independent source for these fields. Where the assignment
also states a field, this one is authoritative: the ТЭХ describes the object as
built, the assignment only states the scope it was handed (BR010).
"""

from __future__ import annotations

import re
import unicodedata
from decimal import Decimal, InvalidOperation
from typing import Any, Sequence

# Label (after folding) -> field key. Labels are matched on the fold of the OCR
# text, so the corrupt forms are what is written here.
_LABELS: dict[str, str] = {
    "вид строительства": "project.construction_kind",
    # OCR folds these two labels into 'вуд строчтельства' and 'уробень': the
    # second letter is read as Latin B and the 'о' as Latin p. Both corrupt
    # forms are listed because which one appears varies between runs.
    "вуд строчтельства": "project.construction_kind",
    "центр питания": "project.supply_point",
    "уровень напряжения, кв": "project.voltage_level_kv",
    "уровень напрядения, кв": "project.voltage_level_kv",
    "уробень напряжения кв": "project.voltage_level_kv",
    "район по гололеду": "project.ice_district",
    "район по ветру": "project.wind_district",
    "район по бетру": "project.wind_district",
}

# Fields whose target cell holds a bare number, so the unit is stripped off the
# OCR value and recorded separately.
_NUMERIC_FIELDS = frozenset({"project.voltage_level_kv"})

# Latin letters PaddleOCR substitutes for Cyrillic ones in Russian text.
_FOLD = {"A": "А", "B": "В", "C": "С", "E": "Е", "H": "Н", "K": "К",
         "M": "М", "O": "О", "P": "Р", "T": "Т", "X": "Х", "y": "у"}

# A label and its value share a row band when their vertical centres are this
# close relative to the text height. OCR rows drift by a few pixels.
_ROW_TOLERANCE = 0.6

# The value cell is written '10 kB' by OCR: Latin k followed by Latin B, which
# is the kV unit misread. The unit test therefore accepts k/к followed by any of
# v, в, or B (the misread 'kB'), in any case.
_VOLTAGE_UNIT = re.compile(r"[kк]\s*[vвb]", re.IGNORECASE)


def _fold(text: str) -> str:
    normalized = unicodedata.normalize("NFKC", str(text))
    folded = "".join(_FOLD.get(char, char) for char in normalized)
    folded = folded.replace(",", " ").replace(".", " ")
    return " ".join(folded.split()).casefold()


_LABELS = {_fold(label): field_key for label, field_key in _LABELS.items()}


def _row_center(box: Sequence[float]) -> tuple[float, float]:
    left, top, right, bottom = box
    return (left, (top + bottom) / 2.0)


def _height(box: Sequence[float]) -> float:
    return max(float(box[3]) - float(box[1]), 1.0)


def _same_row(label_box: Sequence[float], value_box: Sequence[float]) -> bool:
    _, label_center = _row_center(label_box)
    _, value_center = _row_center(value_box)
    return abs(label_center - value_center) <= _ROW_TOLERANCE * _height(label_box)


def _clean_value(text: str) -> str:
    return " ".join(str(text).split()).strip(" ;,.")


def _numeric(value: str) -> str | None:
    match = re.search(r"\d+[.,]?\d*", value)
    if match is None:
        return None
    try:
        number = Decimal(match.group(0).replace(",", "."))
    except InvalidOperation:
        return None
    if not number.is_finite():
        return None
    return format(number.normalize(), "f")


def extract_tep_header(
    blocks: Sequence[dict[str, Any]],
    *,
    page: int,
    column_split: float | None = None,
) -> dict[str, dict[str, Any]]:
    """Read label/value pairs out of the ТЭХ table on one page.

    ``column_split`` is the x coordinate separating labels from values. When it
    is omitted the split is derived from the widest label block, so the caller
    does not have to know the page layout.
    """
    entries = [
        (block, _row_center(block.get("bbox_px") or [0, 0, 0, 0]))
        for block in blocks
        if str(block.get("text", "")).strip()
    ]
    if not entries:
        return {}

    # The table exists only if some recognised label is present.
    label_boxes = [block["bbox_px"] for block, _ in entries
                   if _fold(block["text"]) in _LABELS]
    if not label_boxes:
        return {}
    if column_split is None:
        column_split = max(box[2] for box in label_boxes)

    header: dict[str, dict[str, Any]] = {}
    for block, _ in entries:
        folded = _fold(block["text"])
        field_key = _LABELS.get(folded)
        if field_key is None or field_key in header:
            continue
        label_box = block["bbox_px"]
        # The value must sit to the right, on the same row band.
        candidates = [
            other for other, _ in entries
            if other is not block
            and other["bbox_px"][0] >= column_split
            and _same_row(label_box, other["bbox_px"])
            and _clean_value(other["text"])
        ]
        if not candidates:
            continue
        # Take the nearest block to the right: later columns hold other rows.
        value_block = min(candidates, key=lambda other: other["bbox_px"][0])
        raw = _clean_value(value_block["text"])
        entry: dict[str, Any] = {
            "value": raw,
            "raw_value": raw,
            "page": page,
            "method": "ocr",
            "engine": block.get("engine", "GuardedPaddleOCRAdapter"),
            "bbox_px": list(label_box),
            "value_bbox_px": list(value_block["bbox_px"]),
            "source_role": "working_schedule",
            "ocr_confidence": float(block.get("score") or 0.0),
        }
        if field_key in _NUMERIC_FIELDS and _VOLTAGE_UNIT.search(raw):
            numeric = _numeric(raw)
            if numeric is not None:
                entry["value"] = numeric
                entry["unit"] = "kV"
        header[field_key] = entry
    return header