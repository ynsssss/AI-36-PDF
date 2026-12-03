"""Read-only detection of ruled table borders with PyMuPDF.

This module only reports geometry and cell text. It never decides that a cell
is an engineering fact: callers must still apply the ordinary source rules.

Two vector paths are used:

* ``find_tables`` on the whole page, which is accurate for a table that stands
  alone but merges a data table with the drawing-sheet frame (the outer border
  and the title block) when the two grids touch;
* a line sweep that finds the dense inner grid of such a sheet and asks
  ``find_tables`` to read only that clipped region.

Scanned pages without vector strokes are still reported by the raster reader
in :mod:`ai36_pdf.table_cells`; this module does not guess their geometry.
"""

from __future__ import annotations

import os
import re
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Iterable

import pymupdf


# Sheet-margin labelling.  On a GOST drawing the outer border and the title
# block are ruled like a table, so a page whose only text is one of these
# labels still yields a page-sized "table" with no values in it.  The patterns
# are loose because clipped text and OCR drop letters ("ормат", "опировал").
_STAMP_LINE = re.compile(
    r"взам|инв\.?\s*№|инв\.?\s*n|подп\.?|подпись|изм\.?|кол\.?\s*уч|"
    r"лист|листов|№\s*док|n\s*°?\s*док|формат|ормат|копировал|опировал|масштаб",
    re.IGNORECASE,
)


def sheet_stamp_text(text: str, *, max_other_lines: int = 1) -> bool:
    """True when a page's whole text is sheet-margin labelling.

    A scanned drawing often keeps only the title-block stamps as real text and
    stores the table itself as an image.  Such a page must be read by the
    raster path, not by the vector table finder.
    """
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines or len(text) > 400:
        return False
    other = [
        line for line in lines
        if not _STAMP_LINE.search(line) and not line.isdigit()
    ]
    return len(other) <= max_other_lines


def _stamp_only(record: dict[str, Any], page: Any) -> bool:
    """True for a page-sized grid whose cells only repeat sheet-margin labels.

    The grid spans most of the sheet and carries next to no text, so it is the
    drawing border and stamp rather than a table of values.
    """
    if record.get("sheet_frame") or not record.get("bbox_pt"):
        return False
    if record["nonempty_cells"] > 8:
        return False
    box = record["bbox_pt"]
    page_area = float(page.rect.width) * float(page.rect.height)
    area = (box[2] - box[0]) * (box[3] - box[1])
    if not page_area or area / page_area < 0.60:
        return False
    labels = [
        cell["text"]
        for row in record["rows"]
        for cell in row["cells"]
        if cell and cell["text"]
    ]
    return bool(labels) and all(
        _STAMP_LINE.search(text) or text.isdigit() for text in labels
    )


def _box(value: Any) -> list[float] | None:
    if value is None:
        return None
    values = list(value)
    if len(values) != 4:
        return None
    return [round(float(item), 2) for item in values]


def _cell_text(table: Any, row: int, column: int, extracted: list[list[Any]]) -> str:
    try:
        value = extracted[row][column]
    except (IndexError, TypeError):
        return ""
    return "" if value is None else str(value).strip()


def _table_record(
    page: Any,
    table: Any,
    index: int,
    *,
    method: str = "pymupdf-lines",
    force_frame: bool = False,
    allow_sparse: bool = False,
    warnings: Iterable[str] = (),
) -> dict[str, Any]:
    extracted = table.extract()
    rows: list[dict[str, Any]] = []
    nonempty = 0
    for row_index, row in enumerate(table.rows):
        cells: list[dict[str, Any] | None] = []
        raw_cells = list(row.cells)
        for column in range(table.col_count):
            bbox = _box(raw_cells[column]) if column < len(raw_cells) else None
            text = _cell_text(table, row_index, column, extracted)
            if bbox is None:
                cells.append(None)
                continue
            if text:
                nonempty += 1
            cells.append({"bbox_pt": bbox, "text": text})
        rows.append({"bbox_pt": _box(row.bbox), "cells": cells})

    bbox = _box(table.bbox)
    page_area = float(page.rect.width) * float(page.rect.height)
    area = ((bbox[2] - bbox[0]) * (bbox[3] - bbox[1])) if bbox else 0.0
    messages = list(warnings)
    if table.row_count < 2 or table.col_count < 2:
        messages.append("fewer than two rows or columns")
    if bbox is None or area <= 0:
        messages.append("empty table bbox")
    elif page_area and not 0.005 <= area / page_area <= 0.995:
        messages.append("table area is outside the expected page share")
    if nonempty < 2:
        messages.append("fewer than two non-empty cells")

    sheet_frame = bool(force_frame)
    if bbox is not None and not sheet_frame:
        page_rect = page.rect
        margin = 40.0
        sheet_frame = (
            bbox[0] - page_rect.x0 <= margin
            and page_rect.x1 - bbox[2] <= margin
            and bbox[1] - page_rect.y0 <= margin
            and page_rect.y1 - bbox[3] <= margin
            and area / page_area >= 0.85
        )
    if sheet_frame:
        messages.append("sheet frame and title block, not a data table")

    # A narrow data table sitting inside a large drawing can be reported as one
    # vast grid whose cells are mostly empty.  That is drawing geometry, not a
    # table of values, and must not be offered as a parsed table.
    sparse_page_geometry = False
    if page_area and bbox is not None and not allow_sparse:
        density = nonempty / max(1, int(table.row_count) * int(table.col_count))
        if area / page_area >= 0.40 and density < 0.20 and not sheet_frame:
            sparse_page_geometry = True
            messages.append("sparse grid over a large page area: drawing geometry, not a data table")

    return {
        "table_id": f"p{page.number + 1}:table:{index}",
        "page": page.number + 1,
        "index": index,
        "bbox_pt": bbox,
        "row_count": int(table.row_count),
        "col_count": int(table.col_count),
        "cell_count": int(table.row_count) * int(table.col_count),
        "nonempty_cells": nonempty,
        "rows": rows,
        "method": method,
        "sheet_frame": sheet_frame,
        "plausible": not messages,
        "drawing_geometry": sparse_page_geometry,
        "warnings": messages,
    }


# --------------------------------------------------------------------------- lines


def _segments(page: Any) -> tuple[list[tuple[float, float, float]], list[tuple[float, float, float]]]:
    """Return axis-aligned strokes as ``(x0, x1, y)`` and ``(y0, y1, x)``.

    Nearly horizontal/vertical strokes are accepted with a 0.8 pt tolerance so
    that a slightly skewed vector page still contributes its grid.
    """
    horizontal: list[tuple[float, float, float]] = []
    vertical: list[tuple[float, float, float]] = []
    for drawing in page.get_drawings():
        for item in drawing["items"]:
            if item[0] == "l":
                start, end = item[1], item[2]
                if abs(start.y - end.y) < 0.8 and abs(start.x - end.x) >= 4:
                    horizontal.append((min(start.x, end.x), max(start.x, end.x), start.y))
                elif abs(start.x - end.x) < 0.8 and abs(start.y - end.y) >= 4:
                    vertical.append((min(start.y, end.y), max(start.y, end.y), start.x))
            elif item[0] == "re":
                rect = item[1]
                if rect.width >= 4:
                    horizontal.append((rect.x0, rect.x1, rect.y0))
                    horizontal.append((rect.x0, rect.x1, rect.y1))
                if rect.height >= 4:
                    vertical.append((rect.y0, rect.y1, rect.x0))
                    vertical.append((rect.y0, rect.y1, rect.x1))

    def dedupe(items: list[tuple[float, float, float]]) -> list[tuple[float, float, float]]:
        unique: list[tuple[float, float, float]] = []
        for item in items:
            if not any(
                abs(item[0] - other[0]) < 0.7
                and abs(item[1] - other[1]) < 0.7
                and abs(item[2] - other[2]) < 0.7
                for other in unique
            ):
                unique.append(item)
        return unique

    return dedupe(horizontal), dedupe(vertical)


def _column_spans(
    vertical: list[tuple[float, float, float]], *, merge_gap: float = 4.0
) -> list[tuple[float, float, float]]:
    """Merge broken vertical strokes and return long ``(x, y0, y1)`` spans."""
    by_x: dict[float, list[tuple[float, float]]] = {}
    for y0, y1, x in vertical:
        by_x.setdefault(round(x, 1), []).append((y0, y1))
    spans: list[tuple[float, float, float]] = []
    for x, pieces in by_x.items():
        pieces.sort()
        merged: list[list[float]] = []
        for y0, y1 in pieces:
            if merged and y0 <= merged[-1][1] + merge_gap:
                merged[-1][1] = max(merged[-1][1], y1)
            else:
                merged.append([y0, y1])
        for y0, y1 in merged:
            if y1 - y0 >= 30:
                spans.append((x, y0, y1))
    return spans


def _horizontal_runs(
    horizontal: list[tuple[float, float, float]],
) -> list[tuple[float, float, list[float]]]:
    """Group horizontal strokes with the same width into row runs.

    A data table's outer rules share a span.  The title block often has a rule
    that only partly overlaps, so a line must overlap both the candidate span
    and its own span (>= 60% of the wider, >= 90% of the narrower).
    """
    runs: list[tuple[float, float, list[float]]] = []
    for x0, x1, _ in horizontal:
        width = x1 - x0
        if width < 40:
            continue
        ys: list[float] = []
        for other_x0, other_x1, y in horizontal:
            other_width = other_x1 - other_x0
            overlap = min(x1, other_x1) - max(x0, other_x0)
            if overlap <= 0:
                continue
            if (
                overlap / max(width, other_width) >= 0.60
                and overlap / min(width, other_width) >= 0.90
            ):
                ys.append(round(y, 1))
        ys = sorted(set(ys))
        if len(ys) < 4:
            continue
        current = [ys[0]]
        for y in ys[1:]:
            if y - current[-1] <= 70:
                current.append(y)
            else:
                if len(current) >= 4:
                    runs.append((x0, x1, current))
                current = [y]
        if len(current) >= 4:
            runs.append((x0, x1, current))
    return runs


def _table_bottom(
    horizontal: list[tuple[float, float, float]],
    run: list[float],
    x0: float,
    x1: float,
) -> float:
    """Return the last row rule that spans the full table width.

    Inside a data table every row separator reaches both side borders.  A title
    block welded below it has a different left edge, so its rules are shorter;
    the first such rule marks the true bottom of the data table.  A stamp that
    starts exactly on the table's bottom border is still cut correctly because
    the shared border itself spans the whole width.
    """
    bottom = run[0]
    for y in run:
        full = any(
            abs(rule_y - y) < 0.6 and rx0 <= x0 + 2.5 and rx1 >= x1 - 2.5
            for rx0, rx1, rule_y in horizontal
        )
        if not full:
            break
        bottom = y
    return bottom


def _inner_regions(page: Any) -> list[tuple[float, float, float, float]]:
    """Find dense inner grids inside a drawing-sheet frame.

    The outer sheet border and the title block are also ruled, so a whole-page
    table record often covers the entire sheet.  A real data table is the
    sub-grid whose rows share one width: it starts at its first rule of that
    width and ends at the last full-width rule before the stamp's shorter
    rules.  Side stamps and the bottom title band are discarded geometrically.
    """
    horizontal, vertical = _segments(page)
    # Merge a column's pieces across tall merged cells; the run bounds below
    # still prevent two stacked tables from becoming one region.
    columns = _column_spans(vertical, merge_gap=80.0)
    page_rect = page.rect
    regions: list[tuple[float, float, float, float]] = []
    for x0, x1, ys in _horizontal_runs(horizontal):
        for run in _runs_from(ys):
            # A real table starts at its top rule and ends at the last full
            # width row rule; the stamp below uses shorter rules.  A run may
            # also collect the wider sheet-frame rule when the table touches
            # the frame, so the first rule must fit inside the candidate width.
            top = next(
                (
                    y for y in run
                    if any(
                        abs(rule_y - y) < 0.6
                        and rx0 >= x0 - 2.5
                        and rx1 <= x1 + 2.5
                        for rx0, rx1, rule_y in horizontal
                    )
                ),
                None,
            )
            if top is None:
                continue
            bottom = _table_bottom(horizontal, [y for y in run if y >= top], x0, x1)
            # Two rules only bound a single strip, which is what a title-block
            # band looks like; a data table has at least two data rows.
            if bottom - top < 20 or len([y for y in run if top <= y <= bottom]) < 3:
                continue
            rows_in_run = len([y for y in run if top <= y <= bottom])
            pitch = (bottom - top) / max(1, rows_in_run - 1)
            # A last row can be open at the bottom (the sheet border replaces
            # its rule).  If the columns end about one row below the last rule,
            # that row belongs to the table and is kept.
            ends = [
                column[2]
                for column in columns
                if x0 - 1.5 <= column[0] <= x1 + 1.5
                and column[1] <= bottom + 1.0
                and bottom + 2.0 < column[2] <= bottom + 1.6 * pitch
            ]
            if ends:
                bottom = min(ends)
            active_x = [
                column[0]
                for column in columns
                if x0 - 1.5 <= column[0] <= x1 + 1.5
                and min(column[2], bottom) - max(column[1], top) >= 0.5 * (bottom - top)
            ]
            if len(active_x) < 3:
                continue
            left, right = min(active_x), max(active_x)
            if right - left < 40:
                continue
            # Side stamps (Взам. инв. №, Подп. и дата) are narrow vertical
            # bands at the sheet edge, not tables of values.
            if left <= page_rect.x0 + 20.0 and right - left <= 0.20 * page_rect.width:
                continue
            # The GOST title block fills the bottom-right corner of the sheet.
            # Its rows are ruled like a table but carry signatures, not values.
            # A data table in the bottom-left half is kept.
            in_bottom_band = top >= page_rect.y1 - 0.30 * page_rect.height
            on_right_half = (left + right) / 2.0 >= page_rect.x0 + 0.5 * page_rect.width
            if in_bottom_band and on_right_half:
                continue
            regions.append((left, top, right, bottom))

    # Keep the widest/tallest region and drop contained or overlapping copies
    # produced by the same grid's shorter rules.
    accepted: list[tuple[float, float, float, float]] = []
    for region in sorted(regions, key=lambda item: -((item[2] - item[0]) * (item[3] - item[1]))):
        if any(_contains(other, region) or _overlaps_mostly(other, region) for other in accepted):
            continue
        accepted.append(region)
    return accepted


def _runs_from(ys: list[float]) -> list[list[float]]:
    """Split row boundaries on a gap larger than one row pitch."""
    if not ys:
        return []
    runs = [[ys[0]]]
    for y in ys[1:]:
        if y - runs[-1][-1] <= 70:
            runs[-1].append(y)
        else:
            runs.append([y])
    return [run for run in runs if len(run) >= 4]


def _overlaps_mostly(
    first: tuple[float, float, float, float], second: tuple[float, float, float, float]
) -> bool:
    """True when one region mostly covers the other (a duplicate sub-run)."""
    width = min(first[2], second[2]) - max(first[0], second[0])
    height = min(first[3], second[3]) - max(first[1], second[1])
    if width <= 0 or height <= 0:
        return False
    area = width * height
    smaller = min(
        (first[2] - first[0]) * (first[3] - first[1]),
        (second[2] - second[0]) * (second[3] - second[1]),
    )
    return smaller > 0 and area >= 0.85 * smaller


def _contains(outer: tuple[float, float, float, float], inner: tuple[float, float, float, float]) -> bool:
    tolerance = 2.0
    return (
        inner[0] >= outer[0] - tolerance
        and inner[1] >= outer[1] - tolerance
        and inner[2] <= outer[2] + tolerance
        and inner[3] <= outer[3] + tolerance
    )


def _is_title_block(page: Any, bbox: Any) -> bool:
    """Recognise the GOST title block by its stamp vocabulary."""
    try:
        text = page.get_text("text", clip=pymupdf.Rect(bbox))
    except Exception:
        return False
    words = {word.strip(".,;:()").casefold() for word in text.split()}
    return "изм" in words and ("лист" in words or "подп" in words)


def _left_borders(
    columns: list[tuple[float, float, float]],
    bbox: Any,
    max_pad: float,
    horizontal: list[tuple[float, float, float]],
) -> list[float]:
    """Return vertical borders just left of a table, nearest first.

    A border qualifies only when the table's own row rules reach it.  This
    rejects the ``Взам. инв. №`` side-stamp column, whose rules stop at the
    sheet margin instead of crossing the table.
    """
    table_height = float(bbox.y1 - bbox.y0)
    if table_height <= 0:
        return []
    found = {
        column[0]
        for column in columns
        if bbox.x0 - max_pad <= column[0] < bbox.x0 - 1.0
        and column[2] - column[1] >= 0.75 * table_height
        and column[1] <= bbox.y0 + 2.0
        and column[2] >= bbox.y1 - 2.0
        and any(
            rx0 <= column[0] + 3.0
            and rx1 >= bbox.x1 - 3.0
            and bbox.y0 - 2.0 <= ry <= bbox.y1 + 2.0
            for rx0, rx1, ry in horizontal
        )
    }
    return sorted(found, reverse=True)


def _widen_left(
    page: Any,
    table: Any,
    columns: list[tuple[float, float, float]],
    horizontal: list[tuple[float, float, float]],
) -> Any | None:
    """Re-read a table with its narrow left column, which whole-page finding drops.

    On very wide sheets PyMuPDF can ignore a short first column (for example
    ``N опор``) even though its border is present.  Clipping to that border and
    re-running the finder restores the column.
    """
    bbox = pymupdf.Rect(table.bbox)
    max_pad = min(0.08 * float(page.rect.width), float(bbox.x0 - page.rect.x0))
    if max_pad <= 2.0:
        return None
    for left in _left_borders(columns, bbox, max_pad, horizontal):
        clip = pymupdf.Rect(left - 2.0, bbox.y0 - 1.0, bbox.x1 + 1.0, bbox.y1 + 1.0)
        try:
            found = page.find_tables(clip=clip, strategy="lines")
        except Exception:
            continue
        for candidate in found.tables:
            candidate_bbox = pymupdf.Rect(candidate.bbox)
            if (
                candidate.col_count > table.col_count
                and abs(candidate_bbox.x1 - bbox.x1) <= 2.5
                and abs(candidate_bbox.y0 - bbox.y0) <= 2.5
                and abs(candidate_bbox.y1 - bbox.y1) <= 2.5
            ):
                return candidate
    return None


def _recover_top_rows(
    page: Any,
    record: dict[str, Any],
    region: tuple[float, float, float, float],
    horizontal: list[tuple[float, float, float]],
) -> dict[str, Any]:
    """Prepend table rows that PyMuPDF trimmed above a clipped grid.

    On a sheet where the table's top rule is shared with a drawing, the finder
    can start one row too low even though the vector rules and the text of that
    row are present.  The row is read from the ruled band and from the text
    inside each column, so the table keeps its first line.
    """
    if not record.get("rows") or not record.get("bbox_pt"):
        return record
    table_top = record["bbox_pt"][1]
    if table_top - region[1] <= 2.0:
        return record
    edges = [
        (cell["bbox_pt"][0], cell["bbox_pt"][2])
        for cell in record["rows"][0]["cells"]
        if cell and cell.get("bbox_pt")
    ]
    if len(edges) != record["col_count"]:
        return record
    table_left, table_right = record["bbox_pt"][0], record["bbox_pt"][2]
    rules = sorted({
        round(y, 1)
        for rx0, rx1, y in horizontal
        if region[1] - 0.8 <= y <= table_top + 0.8
        and rx0 <= table_left + 2.0
        and rx1 >= table_right - 2.0
    })
    if not rules or abs(rules[0] - region[1]) > 1.5:
        rules.insert(0, round(region[1], 1))
    if abs(rules[-1] - table_top) > 1.5:
        rules.append(round(table_top, 1))
    extra: list[dict[str, Any]] = []
    for y0, y1 in zip(rules, rules[1:]):
        if y1 - y0 < 4.0:
            continue
        cells: list[dict[str, Any]] = []
        for x0, x1 in edges:
            text = page.get_text("text", clip=pymupdf.Rect(x0 + 1.0, y0 + 1.0, x1 - 1.0, y1 - 1.0))
            cells.append({
                "bbox_pt": [round(x0, 2), round(y0, 2), round(x1, 2), round(y1, 2)],
                "text": " ".join(text.split()),
            })
        extra.append({
            "bbox_pt": [round(edges[0][0], 2), round(y0, 2), round(edges[-1][1], 2), round(y1, 2)],
            "cells": cells,
        })
    if not extra:
        return record
    record["rows"] = extra + record["rows"]
    record["row_count"] += len(extra)
    record["cell_count"] = record["row_count"] * record["col_count"]
    record["nonempty_cells"] += sum(
        1 for row in extra for cell in row["cells"] if cell and cell["text"]
    )
    record["bbox_pt"][1] = extra[0]["bbox_pt"][1]
    if record["nonempty_cells"] >= 2 and "fewer than two non-empty cells" in record["warnings"]:
        record["warnings"].remove("fewer than two non-empty cells")
        record["plausible"] = not record["warnings"]
    return record


def _merge_detached_headers(page: Any, records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Re-read a header row that PyMuPDF split off from its table body.

    On wide sheets the finder sometimes reports the column header as a one-row
    table and the data rows as a second table, because the header rule does not
    touch every column border.  The two parts are joined again and read as one
    grid, so the result keeps the column names together with the values.
    """
    consumed: set[int] = set()
    replacements: dict[int, dict[str, Any]] = {}
    for header_index, header in enumerate(records):
        if header_index in consumed or header.get("sheet_frame"):
            continue
        if header["row_count"] != 1 or header["col_count"] < 2:
            continue
        header_box = header["bbox_pt"]
        if not header_box:
            continue
        best: tuple[float, int] | None = None
        for body_index, body in enumerate(records):
            if body_index == header_index or body_index in consumed:
                continue
            if body.get("sheet_frame") or body["row_count"] < 2 or not body["bbox_pt"]:
                continue
            body_box = body["bbox_pt"]
            gap = body_box[1] - header_box[3]
            pitch = (body_box[3] - body_box[1]) / max(1, body["row_count"])
            if gap < -1.0 or gap > max(18.0, 1.4 * pitch):
                continue
            if header_box[0] < body_box[0] - 8.0 or header_box[2] > body_box[2] + 8.0:
                continue
            if best is None or gap < best[0]:
                best = (gap, body_index)
        if best is None:
            continue
        body = records[best[1]]
        body_box = body["bbox_pt"]
        clip = pymupdf.Rect(
            min(header_box[0], body_box[0]) - 6.0, header_box[1] - 6.0,
            max(header_box[2], body_box[2]) + 3.0, body_box[3] + 2.0,
        )
        try:
            found = page.find_tables(clip=clip, strategy="lines")
        except Exception:
            continue
        merged = None
        for table in found.tables:
            candidate = pymupdf.Rect(table.bbox)
            if candidate.y0 > header_box[1] + 2.0 or candidate.y1 < body_box[3] - 2.0:
                continue
            if table.row_count < header["row_count"] + body["row_count"] - 1:
                continue
            if table.col_count < body["col_count"]:
                continue
            merged = table
            break
        if merged is None:
            continue
        record = _table_record(page, merged, body["index"], method="pymupdf-lines-header")
        consumed.update({header_index, best[1]})
        replacements[best[1]] = record
    result: list[dict[str, Any]] = []
    for index, record in enumerate(records):
        if index in consumed and index not in replacements:
            continue
        result.append(replacements.get(index, record))
    return result


# ------------------------------------------------------------------------- driver


def _detect_chunk(args: tuple[str, str, tuple[int, ...]]
                  ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Read a page subset in one worker; called only from ``detect_tables``."""
    pdf_path, strategy, pages = args
    return detect_tables(pdf_path, strategy=strategy, pages=set(pages), workers=1)


def detect_tables(
    pdf_path: str | Path, *, strategy: str = "lines",
    pages: set[int] | None = None, workers: int | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return ``(tables, warnings)`` for all pages using PyMuPDF's ruled-table finder.

    A table record is evidence about layout only.  ``plausible`` is a coarse
    quality flag for the reader, not an admission decision.  Pages are
    independent, so the default path reads them in parallel and merges the
    records back in page order; ``pages`` and ``workers`` exist for that split.
    """
    if pages is None and workers != 1:
        with pymupdf.open(Path(pdf_path)) as document:
            numbers = [page.number + 1 for page in document]
        available = (max(1, (os.cpu_count() or 2) - 1)
                     if workers is None else max(1, workers))
        count = min(len(numbers), available)
        if count > 1:
            chunks = [tuple(numbers[i::count]) for i in range(count)]
            results = []
            with ProcessPoolExecutor(max_workers=count) as pool:
                futures = [pool.submit(_detect_chunk,
                                       (str(pdf_path), strategy, chunk))
                           for chunk in chunks if chunk]
                for future in as_completed(futures):
                    results.append(future.result())
            tables = [record for part, _ in results for record in part]
            warnings = [warning for _, part in results for warning in part]
            # Chunks are interleaved; a stable page sort restores the serial
            # order without reordering records or warnings inside one page.
            tables.sort(key=lambda record: record.get('page') or 0)
            warnings.sort(key=lambda warning: warning.get('page') or 0)
            return tables, warnings
    tables: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    with pymupdf.open(Path(pdf_path)) as document:
        for page in document:
            if pages is not None and page.number + 1 not in pages:
                continue
            try:
                found = page.find_tables(strategy=strategy)
            except Exception as error:  # a broken page must not hide the rest
                warnings.append({
                    "page": page.number + 1,
                    "code": "TABLE_DETECTION_ERROR",
                    "message": f"{type(error).__name__}: {error}",
                })
                continue

            horizontal, vertical = _segments(page)
            columns = _column_spans(vertical)
            records: list[dict[str, Any]] = []
            for index, table in enumerate(found.tables):
                try:
                    widened = None
                    if table.row_count >= 2 and table.col_count >= 2:
                        widened = _widen_left(page, table, columns, horizontal)
                    record = _table_record(page, widened or table, index)
                except Exception as error:
                    warnings.append({
                        "page": page.number + 1,
                        "table_index": index,
                        "code": "TABLE_RECORD_ERROR",
                        "message": f"{type(error).__name__}: {error}",
                    })
                    continue
                if record.get("drawing_geometry"):
                    warnings.append({
                        "page": page.number + 1,
                        "table_index": index,
                        "code": "TABLE_GEOMETRY_SKIPPED",
                        "message": "a sparse grid over most of a drawing sheet is geometry, not a table",
                    })
                    continue
                if _stamp_only(record, page):
                    warnings.append({
                        "page": page.number + 1,
                        "table_index": index,
                        "code": "TABLE_STAMP_SKIPPED",
                        "message": "a page-sized grid of sheet stamps is not a data table",
                    })
                    continue
                records.append(record)

            # When a table is welded to the sheet frame, the whole-page finder
            # reports one grid over the entire sheet.  Read the dense inner
            # grids separately instead of treating the frame as the table.
            if any(record["sheet_frame"] for record in records):
                solid = [
                    record["bbox_pt"] for record in records
                    if not record["sheet_frame"] and record.get("bbox_pt")
                ]
                next_index = len(records)
                for region in _inner_regions(page):
                    if any(_mostly_inside(box, region) for box in solid):
                        continue
                    clip = pymupdf.Rect(
                        region[0] - 3.0, region[1] - 3.0,
                        region[2] + 3.0, region[3] + 3.0,
                    )
                    try:
                        inner = page.find_tables(clip=clip, strategy=strategy)
                    except Exception as error:
                        warnings.append({
                            "page": page.number + 1,
                            "code": "TABLE_CLIP_ERROR",
                            "message": f"{type(error).__name__}: {error}",
                        })
                        continue
                    for table in inner.tables:
                        if not _near_region(table.bbox, region):
                            continue
                        if not table.row_count >= 2 or not table.col_count >= 2:
                            continue
                        title = _is_title_block(page, table.bbox)
                        if title:
                            # The sheet-frame record already covers the stamp;
                            # a second title-block grid only adds noise.
                            break
                        if table.row_count >= 2 and table.col_count >= 2:
                            table = _widen_left(page, table, columns, horizontal) or table
                        try:
                            record = _table_record(
                                page, table, next_index,
                                method="pymupdf-lines-clip",
                                force_frame=title,
                                allow_sparse=True,
                            )
                        except Exception as error:
                            warnings.append({
                                "page": page.number + 1,
                                "code": "TABLE_RECORD_ERROR",
                                "message": f"{type(error).__name__}: {error}",
                            })
                            break
                        if record.get("drawing_geometry") or record["nonempty_cells"] < 2:
                            break
                        if _stamp_only(record, page):
                            break
                        record = _recover_top_rows(page, record, region, horizontal)
                        records.append(record)
                        next_index += 1
                        break
            records = _merge_detached_headers(page, records)
            tables.extend(records)
    return tables, warnings


def _mostly_inside(box: list[float], region: tuple[float, float, float, float]) -> bool:
    """True when most of the candidate region already sits in a solid table."""
    width = region[2] - region[0]
    height = region[3] - region[1]
    if width <= 0 or height <= 0:
        return False
    overlap_width = max(0.0, min(box[2], region[2]) - max(box[0], region[0]))
    overlap_height = max(0.0, min(box[3], region[3]) - max(box[1], region[1]))
    return overlap_width * overlap_height >= 0.85 * width * height


def _near_region(bbox: Any, region: tuple[float, float, float, float]) -> bool:
    """True when the found table sits inside the detected vector region.

    The finder may trim a row at the top of a clipped grid, so the table does
    not have to touch every region edge; it must not leave the region.
    """
    bbox = pymupdf.Rect(bbox)
    tolerance = 6.0
    return (
        float(bbox.x0) >= region[0] - tolerance
        and float(bbox.y0) >= region[1] - tolerance
        and float(bbox.x1) <= region[2] + tolerance
        and float(bbox.y1) <= region[3] + tolerance
    )
