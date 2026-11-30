"""Registered КЛ (cable-line) sheet support: field catalog and controlled placement.

No real cable-line document is registered in this repository besides the
quarantined 7162110 delivery (never read, never used for setup), so the КЛ
sheets have no planner route yet. What they do have is a fully registered
structure in the template profile. This module gives both КЛ sheets an
explicit, check-preserving test surface:

* the field catalog is derived from the registered profile, never guessed;
* controlled writes are clearly synthetic - every value carries the
  ``кл-тест`` marker and the column's own header path, so a test workbook can
  never be mistaken for business data;
* writes only ever go through :func:`ai36_pdf.template.export_workbook`,
  which re-checks the blank hash, the allowed cells, the integrity snapshot
  and the written values (readback).

Row is placement only; no business semantics are invented here.
"""
from __future__ import annotations

import re
from typing import Any, Mapping

KL_SHEET_PREFIX = "КЛ-"
CONTROLLED_TEST_MARKER = "кл-тест"
_CELL_PATTERN = re.compile(r"^([A-Z]+)([1-9][0-9]*)$")


VOLTAGES = {'КЛ-0,4кВ': (0.4,), 'КЛ-6-10кВ': (6, 10)}
OBJECT = 'Характеристики строящегося/реконструируемого объекта / '
HEADERS = {
    'cable.mark': OBJECT + 'Марка',
    'cable.voltage_kv': OBJECT + 'Уровень напряжения, кВ',
    'cable.route_km': OBJECT + 'Протяженность по трассе, км',
    'cable.installed_km': OBJECT + 'Протяженность кабеля, км',
}

class CablePlacementError(ValueError):
    """Raised when a controlled КЛ write does not fit the registered sheet."""


def kl_sheets(profile: Mapping[str, Any]) -> list[str]:
    """Registered cable-line sheet names, in workbook order."""
    return [name for name in (profile.get("sheets") or {}) if name.startswith(KL_SHEET_PREFIX)]


def kl_row_catalog(profile: Mapping[str, Any], sheet: str) -> list[dict[str, Any]]:
    """Writable field catalog of one КЛ sheet, column by column.

    A column is a catalog field only if its header path is registered and its
    body cells are writable at the sheet's body start row.
    """
    sheets = profile.get("sheets") or {}
    if sheet not in sheets:
        raise CablePlacementError(f"sheet {sheet!r} is not registered")
    sheet_profile = sheets[sheet]
    allowed = set(sheet_profile.get("allowed_write_cells") or ())
    body_start = int(sheet_profile["body_start_row"])
    catalog = []
    for column, header_path in (sheet_profile.get("header_paths") or {}).items():
        if not header_path or f"{column}{body_start}" not in allowed:
            continue
        catalog.append({"column": column, "header_path": header_path})
    catalog.sort(key=lambda item: item["column"])
    return catalog


def controlled_cable_writes(
    profile: Mapping[str, Any],
    sheet: str,
    *,
    rows: int = 2,
    label: str = CONTROLLED_TEST_MARKER,
) -> list[dict[str, Any]]:
    """Build clearly-synthetic writes for one controlled КЛ row block.

    Every value embeds the controlled marker and the column's registered
    header path; the writes are meant for a throwaway test workbook, never for
    a delivery.
    """
    sheets = profile.get("sheets") or {}
    if sheet not in sheets:
        raise CablePlacementError(f"sheet {sheet!r} is not registered")
    if not sheet.startswith(KL_SHEET_PREFIX):
        raise CablePlacementError(f"sheet {sheet!r} is not a КЛ sheet")
    sheet_profile = sheets[sheet]
    allowed = set(sheet_profile.get("allowed_write_cells") or ())
    body_start = int(sheet_profile["body_start_row"])
    body_end = int(sheet_profile.get("body_end_row") or sheet_profile["max_row"])
    if not str(rows).isdigit() or rows < 1:
        raise CablePlacementError("rows must be a positive integer")
    if body_start + rows - 1 > body_end:
        raise CablePlacementError(
            f"sheet {sheet}: requested rows {rows} exceed the registered body block"
        )
    catalog = kl_row_catalog(profile, sheet)
    writes: list[dict[str, Any]] = []
    for offset in range(rows):
        row = body_start + offset
        for item in catalog:
            cell = f"{item['column']}{row}"
            if cell not in allowed:
                raise CablePlacementError(
                    f"sheet {sheet}: catalog column {item['column']} is not writable at row {row}"
                )
            writes.append({
                "fact_id": f"controlled:{sheet}:{row}:{item['column']}",
                "entity_id": f"controlled-kl-test:{sheet}:{row}",
                "sheet": sheet,
                "cell": cell,
                "row": row,
                "row_role": "controlled_kl_test",
                "field_key": f"controlled.kl_test.{item['column'].lower()}",
                "semantic_header_path": item["header_path"],
                "value": f"{label} {row - body_start + 1} / {item['header_path']}",
            })
    return writes


def controlled_kl_export(
    profile: Mapping[str, Any],
    blank_template_path: str,
    output_path: str,
    *,
    rows_per_sheet: int = 2,
) -> dict[str, Any]:
    """Run the controlled test on every registered КЛ sheet.

    Writes a throwaway workbook through the standard exporter and returns the
    per-sheet write counts plus the exporter's validation report. The output
    must be a new file; the registered blank is never modified.
    """
    from pathlib import Path

    from ai36_pdf.template import export_workbook

    output = Path(output_path).expanduser().resolve()
    if output.exists():
        raise CablePlacementError(f"refusing to overwrite {output}")
    writes: list[dict[str, Any]] = []
    per_sheet: dict[str, int] = {}
    for sheet in kl_sheets(profile):
        sheet_writes = controlled_cable_writes(profile, sheet, rows=rows_per_sheet)
        writes.extend(sheet_writes)
        per_sheet[sheet] = len(sheet_writes)
    if not writes:
        raise CablePlacementError("the profile registers no КЛ sheets")
    result = export_workbook(blank_template_path, output, profile, writes=writes)
    return {
        "schema_version": "1.0.0",
        "mode": "controlled_kl_test",
        "marker": CONTROLLED_TEST_MARKER,
        "sheets": per_sheet,
        "writes": len(writes),
        "rows_per_sheet": rows_per_sheet,
        "output": str(output),
        "validation_report": result["validation_report"],
    }
