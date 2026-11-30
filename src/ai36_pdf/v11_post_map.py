"""Post-map row placement: carry a saved v10 mapping onto the registered v11 blank.

Why a separate step
-------------------
A saved semantic-mapping artifact is bound to the profile it was produced
against (``semantic artifact belongs to another profile``), and that binding
is the integrity boundary: re-stamping the artifact with the v11 profile
digest would be a hash substitution, not a migration. The registered v11
blank instead keeps every v10 row and only appends engineering rows, so a
saved v10 mapping result can be re-placed row by row:

* engineering writes keep their exact coordinates - every row the v10
  profile registered is still the same engineering row in v11;
* Notes-only document rows are re-allocated into the v11 Notes block, because
  the v10 Notes rows (10+) became engineering body rows in v11: copying them
  verbatim would silently write saved notes into the new engineering grid;
* values, entity ids, fact ids and source references are carried over
  verbatim; row is placement, not data.

Nothing is weakened and nothing is re-stamped: every v10 entry is first
re-verified against its own registered v10 profile, every placement is
re-verified against the registered v11 profile, and the final workbook is
written by :func:`ai36_pdf.template.export_workbook`, which re-checks the
v11 blank hash, the allowed cells, the structural integrity snapshot and the
written values (readback). The saved v10 artifact itself is never edited.
"""
from __future__ import annotations

import re
from typing import Any, Mapping, Sequence

NOTES_FIELD_KEY = "review.notes"
PARENT_NOTES_ROLES = ("parent_notes",)
DOCUMENT_NOTES_ROLES = ("document_notes", "parent_notes_continuation")
_CELL_PATTERN = re.compile(r"^([A-Z]+)([1-9][0-9]*)$")


class PlacementError(ValueError):
    """Raised when a saved v10 mapping cannot be placed onto the v11 blank."""


def _cell_parts(cell: Any, *, context: str) -> tuple[str, int]:
    if not isinstance(cell, str):
        raise PlacementError(f"{context}: cell must be a coordinate string")
    match = _CELL_PATTERN.match(cell)
    if match is None:
        raise PlacementError(f"{context}: invalid cell coordinate {cell!r}")
    return match.group(1), int(match.group(2))


def _registered_body_end(sheet: Mapping[str, Any]) -> int:
    explicit = sheet.get("body_end_row")
    if explicit is not None:
        return int(explicit)
    notes = sheet.get("notes") or {}
    return int(notes.get("engineering_body_end_row") or sheet["max_row"])


def _sheet_geometry(profile: Mapping[str, Any], sheet: str) -> dict[str, Any]:
    sheets = profile.get("sheets") or {}
    if sheet not in sheets:
        raise PlacementError(f"sheet {sheet!r} is not registered in the profile")
    sheet_profile = sheets[sheet]
    return {
        "body_start_row": int(sheet_profile["body_start_row"]),
        "body_end_row": _registered_body_end(sheet_profile),
        "max_row": int(sheet_profile["max_row"]),
        "allowed": set(sheet_profile.get("allowed_write_cells") or ()),
        "header_paths": dict(sheet_profile.get("header_paths") or {}),
        "notes": sheet_profile.get("notes") or None,
    }


def _require_entry_shape(entry: Mapping[str, Any], index: int) -> None:
    for key in ("sheet", "cell", "row", "row_role", "field_key", "value"):
        if key not in entry:
            raise PlacementError(f"trace entry {index} has no {key!r}")


def place_saved_v10_writes(
    trace_entries: Sequence[Mapping[str, Any]],
    v10_profile: Mapping[str, Any],
    v11_profile: Mapping[str, Any],
) -> dict[str, Any]:
    """Re-place saved v10 writes onto the registered v11 layout.

    Returns ``{'writes': [...], 'report': {...}}``. Each returned write keeps
    every original trace field verbatim; only ``row``/``cell`` describe the
    v11 placement, and re-allocated entries additionally carry ``v10_cell``
    and ``v10_row`` so the history stays explicit.
    """

    if not isinstance(trace_entries, Sequence) or not trace_entries:
        raise PlacementError("trace entries must be a non-empty list")

    sheets_seen: dict[str, dict[str, Any]] = {}
    for index, entry in enumerate(trace_entries):
        _require_entry_shape(entry, index)
        sheet = entry["sheet"]
        if sheet not in sheets_seen:
            v10 = _sheet_geometry(v10_profile, sheet)
            v11 = _sheet_geometry(v11_profile, sheet)
            if v10["header_paths"] != v11["header_paths"]:
                raise PlacementError(
                    f"sheet {sheet}: header paths changed between v10 and v11; "
                    "saved placements cannot be carried over"
                )
            v10_document_rows = set((v10["notes"] or {}).get("document_rows") or ())
            v11_document_rows = set((v11["notes"] or {}).get("document_rows") or ())
            if v11["body_end_row"] < v10["body_end_row"]:
                raise PlacementError(
                    f"sheet {sheet}: v11 engineering body no longer covers the v10 rows"
                )
            sheets_seen[sheet] = {
                "v10": v10,
                "v11": v11,
                "v10_document_rows": v10_document_rows,
                "v11_document_rows": v11_document_rows,
                "v11_document_iterator": iter(
                    sorted((v11["notes"] or {}).get("document_rows") or [])
                ),
                "engineering_rows_by_entity": {},
            }

    writes: list[dict[str, Any]] = []
    occupied: set[tuple[str, str]] = set()
    counts = {
        "engineering_writes_kept": 0,
        "parent_notes_writes_kept": 0,
        "document_notes_writes_reallocated": 0,
    }
    reallocated = []

    def target_cell(sheet: str, column: str, row: int, *, context: str) -> str:
        state = sheets_seen[sheet]
        cell = f"{column}{row}"
        if cell not in state["v11"]["allowed"]:
            raise PlacementError(f"{context}: {sheet}!{cell} is not writable in v11")
        if (sheet, cell) in occupied:
            raise PlacementError(f"{context}: {sheet}!{cell} collides with an earlier write")
        return cell

    # First pass: engineering rows keep their coordinates; remember which row
    # each entity landed on so parent notes can be cross-checked against them.
    positions: dict[int, int] = {}
    for index, entry in enumerate(trace_entries):
        if entry["field_key"] == NOTES_FIELD_KEY:
            continue
        sheet = entry["sheet"]
        state = sheets_seen[sheet]
        column, row = _cell_parts(entry["cell"], context=f"trace entry {index}")
        if row != entry["row"] or type(entry["row"]) is not int:
            raise PlacementError(f"trace entry {index}: cell and row disagree")
        context = f"trace entry {index}"
        if not state["v10"]["body_start_row"] <= row <= state["v10"]["body_end_row"]:
            raise PlacementError(
                f"{context}: {sheet} row {row} is outside the registered v10 engineering body"
            )
        if row in state["v10_document_rows"]:
            raise PlacementError(
                f"{context}: {sheet} row {row} is a v10 Notes-only row, not an engineering row"
            )
        if f"{column}{row}" not in state["v10"]["allowed"]:
            raise PlacementError(
                f"{context}: {sheet}!{column}{row} is not writable in the registered v10 blank"
            )
        if row in state["v11_document_rows"]:
            raise PlacementError(
                f"{context}: {sheet} row {row} became a v11 Notes-only row"
            )
        cell = target_cell(sheet, column, row, context=context)
        write = dict(entry)
        write["cell"] = cell
        write["row"] = row
        write["sheet"] = sheet
        occupied.add((sheet, cell))
        if entry.get("row_entity_id") is not None:
            state["engineering_rows_by_entity"].setdefault(
                str(entry["row_entity_id"]), set()
            ).add(row)
        positions[id(write)] = index
        writes.append(write)
        counts["engineering_writes_kept"] += 1

    # Second pass: notes. Parent notes stay with their parent's engineering
    # row; Notes-only document rows are re-allocated into the v11 Notes block.
    for index, entry in enumerate(trace_entries):
        if entry["field_key"] != NOTES_FIELD_KEY:
            continue
        sheet = entry["sheet"]
        state = sheets_seen[sheet]
        column, row = _cell_parts(entry["cell"], context=f"trace entry {index}")
        if f"{column}{row}" not in state["v10"]["allowed"]:
            raise PlacementError(
                f"trace entry {index}: {sheet}!{column}{row} is not writable in the registered v10 blank"
            )
        if entry["row_role"] in PARENT_NOTES_ROLES:
            context = f"trace entry {index} (parent notes)"
            if not state["v10"]["body_start_row"] <= row <= state["v10"]["body_end_row"]:
                raise PlacementError(
                    f"{context}: parent row {row} is outside the v10 engineering body"
                )
            parent = entry.get("row_entity_id") or entry.get("entity_id")
            if parent is not None and state["engineering_rows_by_entity"]:
                placed_rows = state["engineering_rows_by_entity"].get(str(parent))
                if placed_rows and row not in placed_rows:
                    raise PlacementError(
                        f"{context}: parent {parent} moved from row {row} to {sorted(placed_rows)}"
                    )
            if row in state["v11_document_rows"]:
                raise PlacementError(
                    f"{context}: parent row {row} became a v11 Notes-only row"
                )
            cell = target_cell(sheet, column, row, context=context)
            write = dict(entry)
            write["cell"] = cell
            write["row"] = row
            write["sheet"] = sheet
            occupied.add((sheet, cell))
            positions[id(write)] = index
            writes.append(write)
            counts["parent_notes_writes_kept"] += 1
            continue
        if entry["row_role"] not in DOCUMENT_NOTES_ROLES:
            raise PlacementError(
                f"trace entry {index}: unknown notes row_role {entry['row_role']!r}"
            )
        context = f"trace entry {index} (document notes)"
        if not row in state["v10_document_rows"]:
            raise PlacementError(
                f"{context}: v10 row {row} is not a registered v10 Notes-only row"
            )
        try:
            new_row = next(state["v11_document_iterator"])
        except StopIteration as exc:
            raise PlacementError(
                f"{context}: the v11 Notes-only block cannot hold the saved notes"
            ) from exc
        if new_row <= state["v11"]["body_end_row"]:
            raise PlacementError(
                f"{context}: re-allocation target row {new_row} is an engineering row"
            )
        cell = target_cell(sheet, column, new_row, context=context)
        write = dict(entry)
        write["v10_cell"] = f"{column}{row}"
        write["v10_row"] = row
        write["cell"] = cell
        write["row"] = new_row
        write["sheet"] = sheet
        occupied.add((sheet, cell))
        positions[id(write)] = index
        writes.append(write)
        reallocated.append([f"{sheet}!{column}{row}", f"{sheet}!{cell}"])
        counts["document_notes_writes_reallocated"] += 1

    # Restore the original trace order so the placement stays auditable
    # against the saved v10 run entry by entry.
    writes.sort(key=lambda item: positions[id(item)])
    report = {
        "schema_version": "1.0.0",
        "mode": "post_map_row_placement",
        "sheets": {
            sheet: {
                "v10_body_end_row": state["v10"]["body_end_row"],
                "v11_body_end_row": state["v11"]["body_end_row"],
                "v10_document_rows": (
                    min(state["v10_document_rows"]), max(state["v10_document_rows"])
                ) if state["v10_document_rows"] else None,
                "v11_document_rows": (
                    min(state["v11_document_rows"]), max(state["v11_document_rows"])
                ) if state["v11_document_rows"] else None,
                "header_paths_identical": True,
            }
            for sheet, state in sheets_seen.items()
        },
        "placement": {
            **counts,
            "total_writes": len(writes),
            "document_notes_reallocated_first_last": (
                reallocated[0], reallocated[-1]
            ) if reallocated else None,
        },
        "statement": (
            "Saved v10 answers are carried over verbatim; the v10 artifact was not "
            "edited and no profile hash was substituted. Rows are placement only."
        ),
    }
    return {"writes": writes, "report": report}
