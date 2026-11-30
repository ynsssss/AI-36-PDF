"""Group OCR boxes into raw table-line candidates without assigning semantics.

This is intentionally a review aid, not a table parser: boxes are clustered by
nearby geometry after a multi-column header is found. Item, unit, quantity, and
parent-support relationships are not normalized or asserted.
"""

from __future__ import annotations

import re
import statistics
from collections.abc import Mapping, Sequence
from typing import Any


_HEADER_PATTERNS = {
    "position": (r"\bпози", r"\bпоз\b", r"№\s*п\s*/?\s*п"),
    "name": (r"наимен", r"материал", r"обознач"),
    "unit": (r"\bед\b.*\bизм\b", r"ед\s*изм", r"единиц"),
    "quantity": (r"\bкол", r"колич"),
}


def _normalized_text(text: str) -> str:
    return " ".join(re.findall(r"[^\W_]+", text.casefold(), flags=re.UNICODE))


def _block_records(blocks: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    records = []
    for index, block in enumerate(blocks):
        if not isinstance(block, Mapping):
            continue
        text = str(block.get("text") or "").strip()
        box_key = "bbox_px" if block.get("bbox_px") is not None else "bbox_pt"
        box = block.get(box_key)
        if (not text or not isinstance(box, Sequence) or isinstance(box, (str, bytes))
                or len(box) != 4):
            continue
        try:
            x0, y0, x1, y1 = (float(value) for value in box)
        except (TypeError, ValueError):
            continue
        if x1 <= x0 or y1 <= y0:
            continue
        records.append({"index": index, "text": text, "box": list(box),
                        "box_key": box_key,
                        "x0": x0, "y0": y0, "x1": x1, "y1": y1,
                        "categories": _header_categories(text)})
    return records


def _header_categories(text: str) -> set[str]:
    normalized = _normalized_text(text)
    categories = set()
    for category, patterns in _HEADER_PATTERNS.items():
        if any(re.search(pattern, normalized) for pattern in patterns):
            categories.add(category)
    return categories


def _header_window(records: Sequence[dict[str, Any]], median_height: float) -> list[dict[str, Any]]:
    candidates = [record for record in records if record["categories"]]
    candidates.sort(key=lambda record: (record["y0"], record["x0"], record["index"]))
    max_span = max(80.0, 6.0 * median_height)
    best: tuple[tuple[int, int, float], list[dict[str, Any]]] | None = None
    for start in range(len(candidates)):
        for end in range(start + 1, len(candidates) + 1):
            window = candidates[start:end]
            top = min(record["y0"] for record in window)
            bottom = max(record["y1"] for record in window)
            span = bottom - top
            if span > max_span:
                break
            categories = set().union(*(record["categories"] for record in window))
            if len(categories) < 3:
                continue
            score = (len(categories), len(window), -span)
            if best is None or score > best[0]:
                best = (score, list(window))
    return best[1] if best else []


def infer_spatial_rows(blocks: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Return review-only text clusters under a clear multi-column header.

    Each result contains a spatial row index, raw text, source OCR block indices,
    and original boxes. It does not claim that the cluster is a logical table
    row or identify which text is a name, unit, or quantity.
    """
    records = _block_records(blocks)
    if len(records) < 4:
        return []
    median_height = statistics.median(record["y1"] - record["y0"] for record in records)
    header = _header_window(records, median_height)
    if not header:
        return []
    header_ids = {record["index"] for record in header}
    header_bottom = max(record["y1"] for record in header)
    left = min(record["x0"] for record in header) - 2 * median_height
    right = max(record["x1"] for record in header) + 2 * median_height
    body = [record for record in records
            if record["index"] not in header_ids
            and record["y0"] >= header_bottom + 0.2 * median_height
            and record["x0"] >= left and record["x1"] <= right]
    body.sort(key=lambda record: ((record["y0"] + record["y1"]) / 2,
                                  record["x0"], record["index"]))
    if not body:
        return []

    groups: list[list[dict[str, Any]]] = []
    center_tolerance = max(6.0, 0.55 * median_height)
    stop_gap = max(45.0, 2.5 * median_height)
    for record in body:
        if not groups:
            groups.append([record])
            continue
        current = groups[-1]
        current_center = statistics.median((item["y0"] + item["y1"]) / 2
                                           for item in current)
        record_center = (record["y0"] + record["y1"]) / 2
        gap = record_center - current_center
        if gap > stop_gap and groups:
            break
        if gap > center_tolerance:
            groups.append([record])
        else:
            current.append(record)

    rows = []
    for group in groups:
        ordered = sorted(group, key=lambda record: (record["x0"], record["index"]))
        # A lone text box is too weak to call a row; it remains in the complete
        # page evidence and will not be promoted to a table candidate.
        if len(ordered) < 2:
            continue
        raw_text = " ".join(record["text"] for record in ordered)
        if len(_normalized_text(raw_text).split()) < 3 and not re.search(r"\d", raw_text):
            continue
        raw_blocks = [{"block_index": record["index"], "text": record["text"],
                       record["box_key"]: record["box"]} for record in ordered]
        rows.append({"row_index": len(rows),
                     "raw_text": raw_text,
                     "block_indices": [record["index"] for record in ordered],
                     "raw_blocks": raw_blocks})
    return rows
