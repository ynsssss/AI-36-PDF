"""Review-only reconstruction of OCR tokens within an explicitly supplied grid."""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from typing import Any

_DECIMAL = re.compile(r"[+-]?\d+(?:[.,]\d+)?\Z")


def _edges(layout: Mapping[str, Any], name: str) -> list[float]:
    values = layout.get(name)
    if not isinstance(values, (list, tuple)) or len(values) < 2:
        raise ValueError(f"{name} must have at least two edges")
    if any(type(value) not in (int, float) or not math.isfinite(value) for value in values):
        raise ValueError(f"{name} must contain finite numbers")
    if any(left >= right for left, right in zip(values, values[1:])):
        raise ValueError(f"{name} must be strictly increasing")
    return list(values)


def _locate(start: float, end: float, edges: Sequence[float]) -> int | None:
    for index, (left, right) in enumerate(zip(edges, edges[1:])):
        if left <= start < end <= right:
            return index
    return None


def reconstruct_table(
    blocks: Sequence[Mapping[str, Any]], layout: Mapping[str, Any]
) -> dict[str, Any]:
    """Assign OCR blocks only when each full bbox fits one explicit cell.

    Output is always review-required: a grid does not certify OCR readings,
    merged cells, wrapped rows, or engineering quantities. No facts are emitted.
    """
    if not isinstance(layout, Mapping) or not isinstance(layout.get("table_id"), str) or not layout["table_id"]:
        raise ValueError("layout requires a nonempty table_id")
    x_edges, y_edges = _edges(layout, "x_edges"), _edges(layout, "y_edges")
    columns = layout.get("columns")
    if not isinstance(columns, (list, tuple)) or len(columns) != len(x_edges) - 1:
        raise ValueError("columns must match x_edges intervals")
    keys: list[str] = []
    for column in columns:
        if not isinstance(column, Mapping) or not isinstance(column.get("key"), str) or not column["key"]:
            raise ValueError("each column requires a nonempty key")
        if column.get("type") not in ("text", "unit", "decimal"):
            raise ValueError("unsupported column type")
        keys.append(column["key"])
    if len(keys) != len(set(keys)):
        raise ValueError("column keys must be unique")
    if not isinstance(blocks, (list, tuple)):
        raise ValueError("blocks must be a sequence")

    assigned: dict[tuple[int, int], list[tuple[int, Mapping[str, Any]]]] = {}
    unassigned: list[dict[str, Any]] = []
    issues: list[dict[str, Any]] = []
    for index, block in enumerate(blocks):
        if not isinstance(block, Mapping) or not isinstance(block.get("text"), str):
            raise ValueError(f"block {index} requires text")
        bbox = block.get("bbox_px")
        if not isinstance(bbox, (list, tuple)) or len(bbox) != 4 or any(
            type(value) not in (int, float) or not math.isfinite(value) for value in bbox
        ):
            raise ValueError(f"block {index} requires a finite four-value bbox_px")
        x0, y0, x1, y1 = bbox
        if x0 >= x1 or y0 >= y1:
            raise ValueError(f"block {index} requires a positive-area bbox_px")
        row, column = _locate(y0, y1, y_edges), _locate(x0, x1, x_edges)
        if row is None or column is None:
            unassigned.append({"block_index": index, "block": dict(block)})
            issues.append({"code": "UNASSIGNED_BLOCK", "block_index": index,
                           "message": "OCR bbox is outside or crosses an explicit cell boundary"})
            continue
        assigned.setdefault((row, column), []).append((index, block))

    raw_cells: list[dict[str, Any]] = []
    logical_rows: list[dict[str, Any]] = []
    for row in range(len(y_edges) - 1):
        values: dict[str, str] = {}
        for column, key in enumerate(keys):
            entries = sorted(assigned.get((row, column), []),
                             key=lambda item: (item[1]["bbox_px"][1], item[1]["bbox_px"][0], item[0]))
            indices = [index for index, _ in entries]
            raw = [dict(block) for _, block in entries]
            value = "\n".join(block["text"].strip() for _, block in entries if block["text"].strip())
            raw_cells.append({"row": row, "column": column, "key": key,
                              "block_indices": indices, "raw_blocks": raw})
            values[key] = value
            if value and columns[column]["type"] == "decimal" and not _DECIMAL.fullmatch(value):
                issues.append({"code": "INVALID_DECIMAL", "row": row, "column": column,
                               "message": "OCR quantity must be reviewed against the image"})
        logical_rows.append({"row": row, "values": values})
    return {"table_id": layout["table_id"], "status": "review_required",
            "raw_cells": raw_cells, "logical_rows": logical_rows,
            "unassigned_blocks": unassigned, "issues": issues}
