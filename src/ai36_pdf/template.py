"""Hash-keyed, copy-preserving Excel template operations."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import tempfile
import zipfile
from copy import copy
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Iterable, Mapping

from openpyxl import load_workbook
from openpyxl.cell.cell import MergedCell
from openpyxl.styles import Alignment
from openpyxl.utils import get_column_letter, range_boundaries


class UnknownTemplateError(RuntimeError):
    """Raised when an export input is not the registered blank template."""


class TemplateWriteError(ValueError):
    """Raised when a mapping attempts to mutate a forbidden cell."""


def _excel_cell_value(write: Mapping[str, Any]) -> Any:
    """Serialize fields whose approved Excel target is numeric as numbers."""
    value = write.get("value")
    field = write.get("field_key")
    if field not in {"project.voltage_level_kv", "line.nominal_voltage_kv", "length.route_km",
                     "length.wire_km", "cable.voltage_kv", "cable.route_km", "cable.installed_km"}:
        return value
    try:
        number = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise TemplateWriteError(f"{field} must be a decimal number") from exc
    if not number.is_finite():
        raise TemplateWriteError(f"{field} must be finite")
    return number


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _merged_anchor(ws: Any, row: int, column: int) -> Any:
    coordinate = f"{get_column_letter(column)}{row}"
    for merged_range in ws.merged_cells.ranges:
        if coordinate in merged_range:
            return ws.cell(merged_range.min_row, merged_range.min_col)
    return ws.cell(row, column)


def _header_paths(ws: Any, header_rows: Iterable[int] = (1, 2)) -> dict[str, str]:
    paths: dict[str, str] = {}
    for column in range(1, ws.max_column + 1):
        parts: list[str] = []
        for row in header_rows:
            value = _merged_anchor(ws, row, column).value
            if value is not None and str(value).strip() and str(value) not in parts:
                parts.append(str(value).strip())
        paths[get_column_letter(column)] = " / ".join(parts)
    return paths


def _material_slot_groups(header_paths: Mapping[str, str]) -> list[dict[str, Any]]:
    """Pair repeated ``Марка`` and ``Количество`` headers by category and order."""
    categories: dict[str, dict[str, list[tuple[int, str, str]]]] = {}
    for column, path in header_paths.items():
        parts = [part.strip() for part in str(path).split(" / ") if part.strip()]
        if len(parts) < 2:
            continue
        leaf = re.sub(r"\s+", " ", parts[-1]).casefold().replace("ё", "е")
        kind = "mark" if leaf in {"марка", "марка материала"} else None
        if leaf in {"количество", "кол-во", "количество, шт", "количество (шт.)"}:
            kind = "quantity"
        if kind is None:
            continue
        category_name = " / ".join(parts[:-1])
        bucket = categories.setdefault(category_name, {"mark": [], "quantity": []})
        column_number = 0
        for character in column.upper():
            column_number = column_number * 26 + ord(character) - ord("A") + 1
        bucket[kind].append((column_number, column, path))

    groups: list[dict[str, Any]] = []
    for category_name, columns in sorted(categories.items()):
        marks = sorted(columns["mark"])
        quantities = sorted(columns["quantity"])
        if not marks or not quantities:
            continue
        paired_count = min(len(marks), len(quantities))
        normalized_name = re.sub(r"\s+", " ", category_name).strip().casefold().replace("ё", "е")
        category_hash = hashlib.sha256(normalized_name.encode("utf-8")).hexdigest()[:16]
        groups.append({
            "category_id": f"material-category:{category_hash}",
            "category_name": category_name,
            "status": "confirmed" if len(marks) == len(quantities) else "review_required",
            "slots": [
                {
                    "slot_number": index + 1,
                    "mark_column": marks[index][1],
                    "quantity_column": quantities[index][1],
                    "mark_header_path": marks[index][2],
                    "quantity_header_path": quantities[index][2],
                }
                for index in range(paired_count)
            ],
            "unpaired_mark_columns": [item[1] for item in marks[paired_count:]],
            "unpaired_quantity_columns": [item[1] for item in quantities[paired_count:]],
        })
    return groups


def _style_snapshot(cell: Any) -> dict[str, Any]:
    return {
        "style_id": cell.style_id,
        "number_format": cell.number_format,
        "font": str(cell.font),
        "fill": str(cell.fill),
        "border": str(cell.border),
        "alignment": str(cell.alignment),
        "protection": str(cell.protection),
    }


def _sheet_snapshot(ws: Any, header_rows: Iterable[int] = (1, 2)) -> dict[str, Any]:
    header_rows = tuple(header_rows)
    return {
        "max_row": ws.max_row,
        "max_column": ws.max_column,
        "merged_ranges": sorted(str(item) for item in ws.merged_cells.ranges),
        "freeze_panes": str(ws.freeze_panes) if ws.freeze_panes is not None else None,
        "header_values": [
            [ws.cell(row, column).value for column in range(1, ws.max_column + 1)]
            for row in header_rows
        ],
        "header_styles": [
            [_style_snapshot(ws.cell(row, column)) for column in range(1, ws.max_column + 1)]
            for row in header_rows
        ],
        "column_dimensions": {
            get_column_letter(column): {
                "width": ws.column_dimensions[get_column_letter(column)].width,
                "hidden": ws.column_dimensions[get_column_letter(column)].hidden,
                "outline_level": ws.column_dimensions[get_column_letter(column)].outlineLevel,
            }
            for column in range(1, ws.max_column + 1)
        },
        "row_dimensions": {
            str(row): {
                "height": ws.row_dimensions[row].height,
                "hidden": ws.row_dimensions[row].hidden,
                "outline_level": ws.row_dimensions[row].outlineLevel,
            }
            for row in range(1, ws.max_row + 1)
        },
    }


def _workbook_snapshot(
    workbook: Any,
    sheet_profiles: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "sheetnames": list(workbook.sheetnames),
        "sheets": {
            name: _sheet_snapshot(
                workbook[name],
                (sheet_profiles or {}).get(name, {}).get("header_rows", (1, 2)),
            )
            for name in workbook.sheetnames
        },
    }


def _allowed_write_cells(ws: Any, body_start_row: int) -> list[str]:
    cells: list[str] = []
    for row in range(body_start_row, ws.max_row + 1):
        for column in range(1, ws.max_column + 1):
            cell = ws.cell(row, column)
            if not isinstance(cell, MergedCell):
                cells.append(cell.coordinate)
    return cells


_CORE_PROPERTIES_PART = "docProps/core.xml"
_NO_SOURCE_DATE = (1980, 1, 1, 0, 0, 0)  # fixed zip epoch for parts the source lacks


def inherit_source_package_metadata(blank: Path, source: Path) -> dict[str, Any]:
    """Pin a derived blank's package timestamps to the immutable source workbook.

    openpyxl save stamps the current clock into ``dcterms:modified`` of
    ``docProps/core.xml`` and into the local-time stamp of every zip entry
    header, so two builds of the same template produce different bytes and
    ``blank_template_sha256`` would identify one build run instead of the
    registered template. This step keeps the source workbook's own
    ``dcterms:created``/``dcterms:modified`` document properties and the
    source per-entry zip dates; parts without a source counterpart get the
    fixed zip epoch. Nothing else is touched: entry order, names, attributes
    and payloads stay exactly as openpyxl wrote them, apart from the two
    core-xml timestamps.
    """

    with zipfile.ZipFile(source) as archive:
        source_dates = {info.filename: info.date_time for info in archive.infolist()}
        source_core = archive.read(_CORE_PROPERTIES_PART).decode("utf-8")
    pinned_core: dict[str, str] = {}
    for element in ("created", "modified"):
        match = re.search(rf"<dcterms:{element}[^>]*>[^<]*</dcterms:{element}>", source_core)
        if match is None:
            raise TemplateWriteError(f"source workbook has no dcterms:{element}")
        pinned_core[element] = match.group(0)

    with zipfile.ZipFile(blank) as archive:
        entries = [(info, archive.read(info.filename)) for info in archive.infolist()]
        archive_comment = archive.comment
    normalized: list[tuple[Any, bytes]] = []
    for info, payload in entries:
        info.date_time = source_dates.get(info.filename, _NO_SOURCE_DATE)
        if info.filename == _CORE_PROPERTIES_PART:
            text = payload.decode("utf-8")
            for element, replacement in pinned_core.items():
                if not re.search(rf"<dcterms:{element}[^>]*>[^<]*</dcterms:{element}>", text):
                    raise TemplateWriteError(f"blank package has no dcterms:{element}")
                text = re.sub(
                    rf"<dcterms:{element}[^>]*>[^<]*</dcterms:{element}>",
                    lambda _match, _replacement=replacement: _replacement,
                    text,
                )
            payload = text.encode("utf-8")
        normalized.append((info, payload))

    temporary = blank.with_name(blank.name + ".normalized.tmp")
    with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.comment = archive_comment
        for info, payload in normalized:
            archive.writestr(info, payload)
    temporary.replace(blank)
    return {
        "core_properties": pinned_core,
        "entries_pinned": len(normalized),
        "entries_without_source_date": sorted(
            info.filename for info, _ in normalized if info.filename not in source_dates
        ),
    }


def _append_body_rows(ws: Any, body_start_row: int, extra_rows: int) -> int:
    """Append writable body rows cloned from the first body row.

    The registered blank only carries the rows the customer typed into the
    sample block. A larger capacity must therefore be built from the template
    itself: every appended row copies the style, borders and row height of the
    first body row, which keeps headers, units, merges and formulas untouched.
    Appending into a merged range would create a non-anchor cell, so that case
    is rejected instead of silently shifting the block structure.
    """

    if extra_rows < 0 or type(extra_rows) is not int:
        raise ValueError("extra body rows must be a non-negative integer")
    if extra_rows == 0:
        return 0
    if body_start_row > ws.max_row:
        raise ValueError("cannot expand a sheet without a body row")
    first_row = body_start_row
    last_row = ws.max_row
    for offset in range(1, extra_rows + 1):
        target_row = last_row + offset
        for column in range(1, ws.max_column + 1):
            source = ws.cell(first_row, column)
            target = ws.cell(target_row, column)
            if isinstance(source, MergedCell) or isinstance(target, MergedCell):
                raise ValueError(
                    f"cannot clone body row {first_row} into merged cell "
                    f"{get_column_letter(column)}{target_row}"
                )
            target._style = copy(source._style)
        source_dimension = ws.row_dimensions[first_row]
        target_dimension = ws.row_dimensions[target_row]
        if source_dimension.height is not None:
            target_dimension.height = source_dimension.height
    return extra_rows


def derive_blank_template(
    source_path: str | Path,
    blank_path: str | Path,
    *,
    template_id: str = "canonical-ai36-pdf-v1",
    body_start_row: int = 4,
    body_start_rows: Mapping[str, int] | None = None,
    other_materials_sheets: Iterable[str] = (),
    notes_sheets: Iterable[str] = (),
    notes_capacity: int = 128,
    notes_layout: str = "compact",
    body_extra_rows: Mapping[str, int] | None = None,
    inherit_source_timestamps: bool = False,
    parent_profile: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Create a blank copy and return its exact structural profile.

    With ``inherit_source_timestamps=True`` the saved blank also has its
    package timestamps pinned to the immutable source workbook (see
    :func:`inherit_source_package_metadata`), so repeated builds of the same
    inputs register the same ``blank_template_sha256``.
    """

    source = Path(source_path).expanduser().resolve()
    blank = Path(blank_path).expanduser().resolve()
    if not source.is_file():
        raise FileNotFoundError(source)
    if body_start_row < 1:
        raise ValueError("body_start_row must be positive")
    if source == blank:
        raise ValueError("blank template must be a separate file")
    if blank.exists():
        raise TemplateWriteError("blank template destination must be a new file")

    overrides = dict(body_start_rows or {})
    extra_rows = dict(body_extra_rows or {})
    other_sheets = set(other_materials_sheets)
    note_sheets = set(notes_sheets)
    if notes_layout not in {"compact", "source_rows"}:
        raise ValueError("Unknown Notes layout")
    if type(notes_capacity) is not int or not 1 <= notes_capacity <= 4096:
        raise ValueError("notes_capacity must be between 1 and 4096")
    if any(type(value) is not int or value < 1 for value in overrides.values()):
        raise ValueError("per-sheet body start rows must be positive integers")
    if any(type(value) is not int or value < 0 for value in extra_rows.values()):
        raise ValueError("per-sheet extra body rows must be non-negative integers")
    probe = load_workbook(source, read_only=True)
    try:
        if set(overrides) - set(probe.sheetnames):
            raise ValueError("body start override refers to an unknown sheet")
        if set(extra_rows) - set(probe.sheetnames):
            raise ValueError("extra body row override refers to an unknown sheet")
        if any(extra_rows.get(name) and overrides.get(name, body_start_row) < 1
               for name in extra_rows):
            raise ValueError("extra body rows require a body start row")
        if note_sheets - set(probe.sheetnames):
            raise ValueError("Notes column refers to an unknown sheet")
        if any(overrides.get(name, body_start_row) < 2 for name in note_sheets):
            raise ValueError("Notes column requires a header row")
        if other_sheets - set(probe.sheetnames):
            raise ValueError("other materials column refers to an unknown sheet")
        if any(overrides.get(name, body_start_row) < 2 for name in other_sheets):
            raise ValueError("other materials column requires a header row")
    finally:
        probe.close()

    source_hash = _sha256(source)
    if parent_profile is not None and parent_profile.get("blank_template_sha256") != source_hash:
        raise UnknownTemplateError("Parent profile does not identify the source blank")

    blank.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, blank)
    workbook = load_workbook(blank, data_only=False)
    # Merged-cell border styles are registered lazily. Register original
    # headers before adding Notes styles, preserving their registered IDs.
    _workbook_snapshot(workbook, parent_profile.get('sheets', {}) if parent_profile else {
        name: {'header_rows': list(range(1, overrides.get(name, body_start_row)))}
        for name in workbook.sheetnames})
    sheet_profiles: dict[str, Any] = {}
    for sheet_name in workbook.sheetnames:
        ws = workbook[sheet_name]
        sheet_body_start = overrides.get(sheet_name, body_start_row)
        header_rows = list(range(1, sheet_body_start))
        if sheet_name in other_sheets:
            if any(str(value).strip().casefold() == 'прочее'
                   for value in _header_paths(ws, header_rows).values()):
                raise ValueError('Other materials column already exists')
            column = ws.max_column + 1
            ws.cell(1, column, 'Прочее')
            if len(header_rows) > 1:
                ws.merge_cells(start_row=1, start_column=column,
                               end_row=header_rows[-1], end_column=column)
            ws.column_dimensions[get_column_letter(column)].width = 60
        for row in range(sheet_body_start, ws.max_row + 1):
            for column in range(1, ws.max_column + 1):
                cell = ws.cell(row, column)
                if not isinstance(cell, MergedCell):
                    cell.value = None
        original_max_row = ws.max_row
        extra = extra_rows.get(sheet_name, 0)
        appended_rows = _append_body_rows(ws, sheet_body_start, extra) if extra else 0
        original_max_row += appended_rows
        regular_allowed = _allowed_write_cells(ws, sheet_body_start)
        note_config = None
        if sheet_name in note_sheets:
            if "Примечания" in _header_paths(ws, header_rows).values():
                raise ValueError("Notes column already exists")
            column = ws.max_column + 1
            ws.cell(1, column, "Примечания")
            if len(header_rows) > 1:
                ws.merge_cells(start_row=1, start_column=column, end_row=header_rows[-1], end_column=column)
            letter = get_column_letter(column)
            ws.column_dimensions[letter].width = 100
            document_rows = list(range(original_max_row + 1, original_max_row + notes_capacity + 1))
            # Reserve cells in the registered template, never expand at export.
            for row in range(sheet_body_start, document_rows[-1] + 1):
                ws.cell(row, column).number_format = "@"
                ws.cell(row, column).alignment = Alignment(wrap_text=True, vertical="top")
            if notes_layout == "source_rows":
                for row in range(sheet_body_start, document_rows[-1] + 1):
                    ws.row_dimensions[row].height = max(ws.row_dimensions[row].height or 0, 96)
            note_config = {"column": letter, "document_rows": document_rows,
                           "row_role": "document_notes", "max_cell_characters": 32767,
                           "engineering_body_end_row": original_max_row,
                           **({"entry_layout": "source_rows"} if notes_layout == "source_rows" else {})}
        header_paths = _header_paths(ws, header_rows)
        sheet_profiles[sheet_name] = {
            "max_row": ws.max_row,
            "max_column": ws.max_column,
            "header_rows": header_rows,
            "body_start_row": sheet_body_start,
            "body_end_row": original_max_row,
            "body_row_count": original_max_row - sheet_body_start + 1,
            "body_extra_rows": appended_rows,
            "header_paths": header_paths,
            "material_slot_groups": _material_slot_groups(header_paths),
            "allowed_write_cells": _allowed_write_cells(ws, sheet_body_start),
        }
        if note_config:
            sheet_profiles[sheet_name]["notes"] = note_config
            sheet_profiles[sheet_name]["allowed_write_cells"] = regular_allowed + [
                f'{note_config["column"]}{row}'
                for row in range(sheet_body_start, note_config["document_rows"][-1] + 1)]
    workbook.save(blank)
    workbook.close()

    if inherit_source_timestamps:
        inherit_source_package_metadata(blank, source)

    saved = load_workbook(blank, data_only=False)
    profile = {
        "schema_version": "1.0.0",
        "profile_id": template_id,
        "source_workbook_sha256": parent_profile["source_workbook_sha256"] if parent_profile else source_hash,
        **({"parent_blank_template_sha256": source_hash} if parent_profile else {}),
        "blank_template_sha256": _sha256(blank),
        "body_start_row": body_start_row,
        "sheets": sheet_profiles,
        "integrity_snapshot": _workbook_snapshot(saved, sheet_profiles),
    }
    saved.close()
    return profile


def _changed_cells(blank_path: Path, output_path: Path) -> list[str]:
    blank = load_workbook(blank_path, data_only=False)
    output = load_workbook(output_path, data_only=False)
    changed: list[str] = []
    try:
        if blank.sheetnames != output.sheetnames:
            return ["<sheetnames>"]
        for sheet_name in blank.sheetnames:
            before = blank[sheet_name]
            after = output[sheet_name]
            max_row = max(before.max_row, after.max_row)
            max_column = max(before.max_column, after.max_column)
            for row in range(1, max_row + 1):
                for column in range(1, max_column + 1):
                    before_cell = before.cell(row, column)
                    after_cell = after.cell(row, column)
                    if isinstance(before_cell, MergedCell) or isinstance(after_cell, MergedCell):
                        continue
                    if before_cell.value != after_cell.value:
                        changed.append(f"{sheet_name}!{after_cell.coordinate}")
    finally:
        blank.close()
        output.close()
    return changed


def export_workbook(
    blank_template_path: str | Path,
    output_path: str | Path,
    profile: Mapping[str, Any],
    *,
    writes: Iterable[Mapping[str, Any]],
    annotations: Iterable[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """Write mapped values and review comments to an approved blank only."""

    blank = Path(blank_template_path).expanduser().resolve()
    output = Path(output_path).expanduser().resolve()
    if not blank.is_file():
        raise FileNotFoundError(blank)
    if blank == output or output.exists():
        raise TemplateWriteError("export destination must be a new file, separate from the template")
    expected_hash = profile.get("blank_template_sha256")
    actual_hash = _sha256(blank)
    if not isinstance(expected_hash, str) or actual_hash != expected_hash:
        raise UnknownTemplateError(
            f"template hash {actual_hash} is not registered; expected {expected_hash}"
        )

    workbook = load_workbook(blank, data_only=False)
    allowed_by_sheet = {
        name: set(sheet.get("allowed_write_cells", ()))
        for name, sheet in profile.get("sheets", {}).items()
    }
    trace: list[dict[str, Any]] = []
    expected_changed: set[str] = set()
    expected_values: dict[tuple[str, str], Any] = {}
    try:
        for index, write in enumerate(writes):
            sheet_name = write.get("sheet")
            coordinate = write.get("cell")
            if not isinstance(sheet_name, str) or sheet_name not in workbook.sheetnames:
                raise TemplateWriteError(f"writes[{index}] references unknown sheet {sheet_name!r}")
            if not isinstance(coordinate, str):
                raise TemplateWriteError(f"writes[{index}].cell must be a coordinate")
            allowed = allowed_by_sheet.get(sheet_name, set())
            if coordinate not in allowed:
                raise TemplateWriteError(
                    f"writes[{index}] targets forbidden cell {sheet_name}!{coordinate}"
                )
            cell = workbook[sheet_name][coordinate]
            if isinstance(cell, MergedCell):
                raise TemplateWriteError(
                    f"writes[{index}] targets a non-anchor merged cell {sheet_name}!{coordinate}"
                )
            qualified = f"{sheet_name}!{coordinate}"
            if qualified in expected_changed:
                raise TemplateWriteError(f"duplicate write targets {qualified}")
            value = _excel_cell_value(write)
            cell.value = value
            if isinstance(value, str):
                cell.data_type = "s"
            expected_changed.add(qualified)
            expected_values[sheet_name, coordinate] = value
            entry = dict(write)
            entry["cell"] = qualified
            trace.append(entry)

        from openpyxl.comments import Comment
        for annotation in annotations:
            sheet_name, coordinate = annotation['sheet'], annotation['cell']
            if not isinstance(sheet_name, str) or not isinstance(coordinate, str):
                raise TemplateWriteError('review annotation requires sheet and cell strings')
            if coordinate not in allowed_by_sheet.get(sheet_name, set()):
                raise TemplateWriteError('review annotation targets a forbidden cell')
            cell = workbook[sheet_name][coordinate]
            if isinstance(cell, MergedCell):
                raise TemplateWriteError('review annotation targets a non-anchor merged cell')
            text = str(annotation['comment'])
            cell.comment = Comment((cell.comment.text+'\n' if cell.comment else '')+text, 'AI36 review')
            # Comments preserve the registered header style IDs. Adding new
            # fills can renumber duplicate styles on an unrelated worksheet.
        output.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            prefix=f".{output.stem}.", suffix=output.suffix, dir=output.parent, delete=False
        ) as temporary:
            temporary_path = Path(temporary.name)
        workbook.save(temporary_path)
    finally:
        workbook.close()

    try:
        changed = _changed_cells(blank, temporary_path)
        unexpected = sorted(set(changed) - expected_changed)
        saved = load_workbook(temporary_path, data_only=False)
        try:
            integrity_ok = _workbook_snapshot(saved, profile.get("sheets", {})) == profile.get("integrity_snapshot")
            for (sheet_name, coordinate), expected in expected_values.items():
                stored = saved[sheet_name][coordinate]
                actual = stored.value
                if isinstance(expected, Decimal) and actual is not None:
                    if stored.data_type != "n":
                        raise TemplateWriteError(f"Expected numeric Excel cell at {sheet_name}!{coordinate}")
                    actual = Decimal(str(actual))
                if actual != expected:
                    raise TemplateWriteError(f"Excel serialization changed the value at {sheet_name}!{coordinate}")
        finally:
            saved.close()
        errors: list[str] = []
        if unexpected:
            errors.append("unexpected body-cell changes detected")
        if not integrity_ok:
            errors.append("template structural snapshot changed")
        if errors:
            raise TemplateWriteError("; ".join(errors))
        os.replace(temporary_path, output)
    except Exception:
        if temporary_path.exists():
            temporary_path.unlink()
        raise

    report = {
        "schema_version": "1.0.0",
        "profile_id": profile.get("profile_id"),
        "blank_template_sha256": expected_hash,
        "template_integrity": "passed",
        "changed_cells": changed,
        "unexpected_changed_cells": unexpected,
        "errors": [],
    }
    return {"mapping_trace": trace, "validation_report": report, "output_path": str(output)}


def inherit_parent_rows(rows: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Attach the last explicit parent to continuation rows."""

    result: list[dict[str, Any]] = []
    current_parent: Any = None
    for row in rows:
        item = dict(row)
        role = item.get("row_role")
        entity_id = item.get("entity_id")
        if role == "parent" and entity_id is not None:
            current_parent = entity_id
        item["parent_entity_id"] = current_parent
        result.append(item)
    return result
