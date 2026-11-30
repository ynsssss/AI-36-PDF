#!/usr/bin/env python
"""Verify the registered v11 pair against the registered v10 pair.

Checks, all against the actual files (no in-memory shortcuts):

1. anchors  - header values are read back from both blanks cell by cell,
   merged ranges, freeze panes and column widths are compared, and the КЛ
   sheets' registered state (headers, body block, allowed cells) must be
   identical between v10 and v11. The compared anchor count is reported.
2. overflow - a clearly synthetic 12-support block is written through the
   standard exporter (``export_workbook``) onto the v11 blank, read back and
   integrity-checked; the same writes must be refused by the registered v10
   blank. This is a placement test, not business data.
3. КЛ       - the controlled cable test (``ai36_pdf.cable_kl``) runs on both
   КЛ sheets through the same standard exporter on v11 and on v10.
4. planner  - the planner's capacity rule is a membership check on the
   registered ``allowed_write_cells``; the writable support-anchor count is
   recomputed from both profiles and reported.

Outputs are new files only.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from ai36_pdf.cable_kl import controlled_kl_export, kl_row_catalog, kl_sheets  # noqa: E402
from ai36_pdf.template import TemplateWriteError, export_workbook  # noqa: E402

SHEET = "ВЛ-0,4кВ"


def _load_profiles(v10_profile_path: Path, v11_profile_path: Path):
    return json.loads(v10_profile_path.read_text()), json.loads(v11_profile_path.read_text())


def _compare_anchors(v10_blank: Path, v11_blank: Path, v10: dict, v11: dict) -> dict:
    from openpyxl import load_workbook

    before = load_workbook(v10_blank, data_only=False)
    after = load_workbook(v11_blank, data_only=False)
    anchors = 0
    mismatches: list[str] = []
    try:
        if before.sheetnames != after.sheetnames:
            mismatches.append("sheetnames")
        for name in before.sheetnames:
            ws10, ws11 = before[name], after[name]
            header_rows = v10["sheets"][name]["header_rows"]
            for row in header_rows:
                for column in range(1, ws10.max_column + 1):
                    value10 = ws10.cell(row, column).value
                    value11 = ws11.cell(row, column).value
                    anchors += 1
                    if value10 != value11:
                        mismatches.append(f"{name}!{ws10.cell(row, column).coordinate}")
            if str(ws10.freeze_panes) != str(ws11.freeze_panes):
                mismatches.append(f"{name}:freeze_panes")
            anchors += 1
            if sorted(str(r) for r in ws10.merged_cells.ranges) != \
                    sorted(str(r) for r in ws11.merged_cells.ranges):
                mismatches.append(f"{name}:merged_ranges")
            anchors += 1
            widths10 = {letter: ws10.column_dimensions[letter].width
                        for letter in ws10.column_dimensions}
            widths11 = {letter: ws11.column_dimensions[letter].width
                        for letter in ws11.column_dimensions}
            if widths10 != widths11:
                mismatches.append(f"{name}:column_dimensions")
            anchors += 1
        # The v10 engineering rows must survive verbatim in v11.
        for row in range(1, 10):
            if before[SHEET].row_dimensions[row].height != \
                    after[SHEET].row_dimensions[row].height:
                mismatches.append(f"{SHEET}:row {row} height")
            anchors += 1
    finally:
        before.close()
        after.close()
    # Registered КЛ state must be identical between the profile generations.
    for name in kl_sheets(v10):
        for key in ("header_paths", "body_start_row", "allowed_write_cells",
                    "material_slot_groups", "header_rows"):
            anchors += 1
            if v10["sheets"][name][key] != v11["sheets"][name][key]:
                mismatches.append(f"{name}:{key}")
    return {"anchors_compared": anchors, "mismatches": mismatches}


def _support_anchor_capacity(sheet_profile: dict) -> int:
    allowed = set(sheet_profile["allowed_write_cells"])
    body_start = int(sheet_profile["body_start_row"])
    rows = sorted(
        int(cell[1:]) for cell in allowed
        if cell[:1] == "O" and cell[1:].isdigit() and int(cell[1:]) > body_start
        and f"N{cell[1:]}" in allowed and f"P{cell[1:]}" in allowed
    )
    return max(0, len(rows) - 1)


def _controlled_support_writes(count: int) -> list[dict]:
    """Synthetic 12-support block: N/O/P columns, rows 5..(4+count)."""
    writes = []
    for index in range(count):
        row = 5 + index
        for column, value in (
            ("N", f"тест-опора {index + 1}"),
            ("O", f"№{index + 1} (синтетическая опора)"),
            ("P", f"ТЕСТ-{index + 1}"),
        ):
            writes.append({
                "fact_id": f"controlled:overflow:{row}:{column}",
                "entity_id": f"controlled-overflow-test:{row}",
                "sheet": SHEET, "cell": f"{column}{row}", "row": row,
                "row_role": "controlled_overflow_test",
                "field_key": f"controlled.overflow.{column.lower()}",
                "semantic_header_path": "контролируемый тест",
                "value": value,
            })
    return writes


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--v10-blank", default=str(ROOT / "artifacts/templates/canonical_blank.v10.xlsx"))
    parser.add_argument("--v10-profile", default=str(ROOT / "artifacts/templates/canonical_template_profile.v10.json"))
    parser.add_argument("--v11-blank", default=str(ROOT / "artifacts/templates/canonical_blank.v11.xlsx"))
    parser.add_argument("--v11-profile", default=str(ROOT / "artifacts/templates/canonical_template_profile.v11.json"))
    parser.add_argument("--overflow-output", default=str(ROOT / "c2-runs/verify/overflow_v11.xlsx"))
    parser.add_argument("--kl-output-v11", default=str(ROOT / "c2-runs/verify/kl_controlled_v11.xlsx"))
    parser.add_argument("--kl-output-v10", default=str(ROOT / "c2-runs/verify/kl_controlled_v10.xlsx"))
    parser.add_argument("--report", default=str(ROOT / "c2-runs/verify/verify_v11_pair.json"))
    parser.add_argument("--supports", type=int, default=12)
    args = parser.parse_args(argv)

    v10_blank, v11_blank = Path(args.v10_blank), Path(args.v11_blank)
    v10_profile_path, v11_profile_path = Path(args.v10_profile), Path(args.v11_profile)
    overflow_output, kl_v11, kl_v10 = (Path(args.overflow_output), Path(args.kl_output_v11),
                                       Path(args.kl_output_v10))
    report_path = Path(args.report)
    for path in (overflow_output, kl_v11, kl_v10, report_path):
        if path.exists():
            raise SystemExit(f"refusing to overwrite {path}")
    for path in (overflow_output, kl_v11, kl_v10, report_path):
        path.parent.mkdir(parents=True, exist_ok=True)

    v10, v11 = _load_profiles(v10_profile_path, v11_profile_path)

    # 1. anchors
    anchors = _compare_anchors(v10_blank, v11_blank, v10, v11)
    if anchors["mismatches"]:
        raise SystemExit("anchor comparison failed: " + "; ".join(anchors["mismatches"][:10]))

    # 2. overflow through the standard exporter
    writes = _controlled_support_writes(args.supports)
    result = export_workbook(v11_blank, overflow_output, v11, writes=writes)
    from typing import cast

    from openpyxl import load_workbook
    from openpyxl.cell.cell import Cell

    written = load_workbook(overflow_output, data_only=False)
    readback = 0
    try:
        for write in writes:
            actual = cast(Cell, written[write["sheet"]][write["cell"]]).value
            if actual != write["value"]:
                raise SystemExit(f"overflow readback failed at {write['sheet']}!{write['cell']}")
            readback += 1
    finally:
        written.close()
    v10_refusal = None
    v10_overflow_output = overflow_output.with_name(overflow_output.name + ".v10-refused.xlsx")
    try:
        export_workbook(v10_blank, v10_overflow_output, v10, writes=writes)
    except TemplateWriteError as error:
        v10_refusal = str(error)
    finally:
        if v10_overflow_output.exists():
            v10_overflow_output.unlink()
    if v10_refusal is None:
        raise SystemExit("the registered v10 blank accepted the overflow block; gate is broken")
    rows_used = sorted({write["row"] for write in writes})
    if rows_used[-1] <= 9:
        raise SystemExit("the controlled block did not overflow the v10 body")

    # 3. КЛ controlled test on both profile generations
    kl_v11_result = controlled_kl_export(v11, str(v11_blank), str(kl_v11), rows_per_sheet=2)
    kl_v10_result = controlled_kl_export(v10, str(v10_blank), str(kl_v10), rows_per_sheet=2)
    for sheet in kl_sheets(v10):
        if kl_v11_result["sheets"][sheet] != kl_v10_result["sheets"][sheet]:
            raise SystemExit(f"КЛ sheet {sheet} behaved differently on v10 and v11")
    kl_readback = {}
    for label, path, profile in (("v11", kl_v11, v11), ("v10", kl_v10, v10)):
        book = load_workbook(path, data_only=False)
        checked = 0
        try:
            for sheet in kl_sheets(profile):
                for row in range(profile["sheets"][sheet]["body_start_row"],
                                 profile["sheets"][sheet]["body_start_row"] + 2):
                    for item in kl_row_catalog(profile, sheet):
                        cell = f"{item['column']}{row}"
                        if book[sheet][cell].value is None:
                            raise SystemExit(f"КЛ readback failed at {sheet}!{cell}")
                        checked += 1
        finally:
            book.close()
        kl_readback[label] = checked

    # 4. planner rule capacity from the registered profiles
    planner = {
        "sheet": SHEET,
        "rule": "support anchor = writable N,O,P above body_start, last free row reserved for the conductor",
        "v10_support_anchors": _support_anchor_capacity(v10["sheets"][SHEET]),
        "v11_support_anchors": _support_anchor_capacity(v11["sheets"][SHEET]),
        "v10_allowed_rows": sorted({int(cell[1:]) for cell in v10["sheets"][SHEET]["allowed_write_cells"]
                                    if cell[:1] == "N" and cell[1:].isdigit()}),
        "v11_allowed_rows": sorted({int(cell[1:]) for cell in v11["sheets"][SHEET]["allowed_write_cells"]
                                    if cell[:1] == "N" and cell[1:].isdigit()})[:8] + ["..."],
    }

    report = {
        "schema_version": "1.0.0",
        "v10_blank_sha256": __import__("hashlib").sha256(v10_blank.read_bytes()).hexdigest(),
        "v11_blank_sha256": __import__("hashlib").sha256(v11_blank.read_bytes()).hexdigest(),
        "anchors": anchors,
        "overflow_controlled_export": {
            "mode": "clearly synthetic controlled test, not business data",
            "supports": args.supports,
            "rows_used": [rows_used[0], rows_used[-1]],
            "writes": len(writes),
            "readback_cells": readback,
            "template_integrity": result["validation_report"]["template_integrity"],
            "unexpected_changed_cells": result["validation_report"]["unexpected_changed_cells"],
            "v10_refusal": v10_refusal,
        },
        "kl_controlled_test": {
            "v11": {k: v for k, v in kl_v11_result.items() if k != "validation_report"},
            "v11_integrity": kl_v11_result["validation_report"]["template_integrity"],
            "v10_integrity": kl_v10_result["validation_report"]["template_integrity"],
            "readback_cells": kl_readback,
            "catalog_sizes": {sheet: len(kl_row_catalog(v11, sheet)) for sheet in kl_sheets(v11)},
        },
        "planner_rule_capacity": planner,
    }
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n")
    print(json.dumps({
        "anchors_compared": anchors["anchors_compared"],
        "overflow_readback_cells": readback,
        "v10_refusal": v10_refusal[:80],
        "kl_readback": kl_readback,
        "planner_support_anchors": [planner["v10_support_anchors"], planner["v11_support_anchors"]],
        "report": str(report_path),
    }, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
