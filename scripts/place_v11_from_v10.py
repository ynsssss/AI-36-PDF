#!/usr/bin/env python
"""Carry a saved v10 mapping result onto the registered v11 blank.

This is the migration path for saved v10 semantic answers that does not
substitute any hash: the saved v10 artifact stays untouched, the saved v10
trace is re-verified against the registered v10 profile, rows are re-placed
per the registered v11 layout (engineering rows keep their coordinates,
Notes-only rows are re-allocated into the v11 Notes block), and the result
is written by the standard exporter, which re-checks the v11 blank hash, the
allowed cells, the integrity snapshot and every written value.

Outputs are always new files; nothing registered is overwritten.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from ai36_pdf.template import export_workbook  # noqa: E402
from ai36_pdf.v11_post_map import place_saved_v10_writes  # noqa: E402


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def comment_texts(path: Path) -> dict:
    from openpyxl import load_workbook
    wb = load_workbook(path)
    try:
        return {(ws.title, cell.coordinate): cell.comment.text for ws in wb
                for row in ws.iter_rows() for cell in row if cell.comment is not None}
    finally:
        wb.close()


def carry_comments(old, new, source, moves, profile):
    annotations, expected = [], dict(new)
    for key in sorted(old.keys() | source.keys()):
        if old.get(key) == source.get(key):
            continue
        sheet, cell = key
        layout = profile['sheets'][sheet]
        if key not in source or cell not in layout['allowed_write_cells']:
            raise ValueError(f'unexpected comment change: {sheet}!{cell}')
        target = moves.get(key, cell)
        row = int(''.join(filter(str.isdigit,cell)))
        if key not in moves and row in layout.get('notes',{}).get('document_rows',[]):
            raise ValueError(f'cannot place unmapped document comment: {sheet}!{cell}')
        prefix = old[key]+'\n' if key in old else ''
        if (not source[key].startswith(prefix) or new.get((sheet,target)) != old.get(key)
                or (sheet,target) in expected and expected[sheet,target] != new.get((sheet,target))):
            raise ValueError(f'comment base mismatch: {sheet}!{target}')
        annotations.append({'sheet':sheet,'cell':target,'comment':source[key][len(prefix):]})
        expected[sheet,target] = source[key]
    return annotations, expected


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--trace", required=True,
                        help="saved v10 filled.mapping_trace.json")
    parser.add_argument("--v10-profile", required=True,
                        help="registered canonical_template_profile.v10.json")
    parser.add_argument("--profile", required=True,
                        help="registered canonical_template_profile.v11.json")
    parser.add_argument("--template", required=True,
                        help="registered canonical_blank.v11.xlsx")
    parser.add_argument("--output", required=True,
                        help="new filled workbook path (must not exist)")
    parser.add_argument("--v10-output", required=True,
                        help="source workbook with its adjacent .verification.json; required to preserve warnings")
    parser.add_argument("--v10-template", default=str(ROOT/'artifacts/templates/canonical_blank.v10.xlsx'))
    args = parser.parse_args(argv)

    trace_path = Path(args.trace).expanduser().resolve()
    v10_profile_path = Path(args.v10_profile).expanduser().resolve()
    profile_path = Path(args.profile).expanduser().resolve()
    template_path = Path(args.template).expanduser().resolve()
    output = Path(args.output).expanduser().resolve()
    if output.exists():
        raise SystemExit(f"refusing to overwrite {output}")
    report_path = output.with_suffix(".placement.json")
    validation_path = output.with_suffix(".validation_report.json")
    trace_out_path = output.with_suffix(".mapping_trace.json")
    for path in (report_path, validation_path, trace_out_path):
        if path.exists():
            raise SystemExit(f"refusing to overwrite {path}")

    payload = json.loads(trace_path.read_text())
    entries = payload.get("entries") if isinstance(payload, dict) else None
    if not isinstance(entries, list):
        raise SystemExit("trace file must carry an 'entries' list")
    v10_profile = json.loads(v10_profile_path.read_text())
    v11_profile = json.loads(profile_path.read_text())

    placed = place_saved_v10_writes(entries, v10_profile, v11_profile)
    before_path = Path(args.v10_output).resolve()
    receipt = json.loads(before_path.with_suffix('.verification.json').read_text())
    blank = Path(args.v10_template)
    if (sha256(before_path) != receipt['output_workbook']['sha256']
            or sha256(trace_path) != receipt['sidecar_sha256'].get(trace_path.name)
            or sha256(blank) != receipt['blank_template_sha256']
            or sha256(blank) != v10_profile['blank_template_sha256']):
        raise SystemExit('v10 workbook, trace or blank does not match verification receipt')
    moves = {(w['sheet'],w.get('v10_cell',w['cell'])):w['cell'] for w in placed['writes']}
    annotations, expected_comments = carry_comments(comment_texts(blank),comment_texts(template_path),
        comment_texts(before_path),moves,v10_profile)
    result = export_workbook(template_path, output, v11_profile,
                             writes=placed["writes"], annotations=annotations)
    if comment_texts(output) != expected_comments:
        raise SystemExit('comment readback mismatch')
    validation = result["validation_report"]
    if validation["template_integrity"] != "passed":
        raise SystemExit("standard exporter did not pass the v11 integrity check")

    report = placed["report"]
    report['review_comments_carried'] = len(annotations)
    report["history"] = {
        "source_trace": {"path": str(trace_path), "sha256": sha256(trace_path)},
        "v10_profile": {
            "path": str(v10_profile_path),
            "sha256": sha256(v10_profile_path),
            "blank_template_sha256": v10_profile.get("blank_template_sha256"),
        },
        "v11_profile": {
            "path": str(profile_path),
            "sha256": sha256(profile_path),
            "blank_template_sha256": v11_profile.get("blank_template_sha256"),
        },
        "v11_blank": {"path": str(template_path), "sha256": sha256(template_path)},
        "output_workbook": {"path": str(output), "sha256": sha256(output)},
    }
    report["export_verification"] = {
        "blank_template_sha256": validation["blank_template_sha256"],
        "template_integrity": validation["template_integrity"],
        "changed_cells": len(validation["changed_cells"]),
        "unexpected_changed_cells": validation["unexpected_changed_cells"],
        "errors": validation["errors"],
    }
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n")
    validation_path.write_text(json.dumps(validation, ensure_ascii=False, indent=1) + "\n")
    trace_out_path.write_text(json.dumps(
        {"schema_version": "1.0.0", "entries": result["mapping_trace"]},
        ensure_ascii=False, indent=1) + "\n")

    readback = None
    if args.v10_output:
        from typing import cast

        from openpyxl import load_workbook
        from openpyxl.cell.cell import Cell

        v10_output = Path(args.v10_output).expanduser().resolve()
        before = load_workbook(v10_output, data_only=False)
        after = load_workbook(output, data_only=False)
        compared = 0
        mismatches: list[str] = []
        try:
            for write in placed["writes"]:
                old_cell = write.get("v10_cell") or _v10_cell(entries, write)
                sheet = write["sheet"]
                prior = cast(Cell, before[sheet][old_cell])
                current = cast(Cell, after[sheet][write["cell"]])
                if (prior.value, prior.data_type) != (current.value, current.data_type):
                    mismatches.append(f"{sheet}!{old_cell} -> {sheet}!{write['cell']}")
                compared += 1
        finally:
            before.close()
            after.close()
        if mismatches:
            raise SystemExit("readback mismatch against the saved v10 workbook: "
                             + "; ".join(mismatches[:10]))
        readback = {
            "compared_writes": compared,
            "mismatches": 0,
            "statement": "every carried-over value was read back from both workbooks",
        }
        report["readback_against_v10"] = readback
        report["history"]["v10_output_workbook"] = {
            "path": str(v10_output), "sha256": sha256(v10_output),
        }
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n")

    print(json.dumps({
        "output": str(output),
        "writes": report["placement"]["total_writes"],
        "engineering_kept": report["placement"]["engineering_writes_kept"],
        "parent_notes_kept": report["placement"]["parent_notes_writes_kept"],
        "document_notes_reallocated": report["placement"]["document_notes_writes_reallocated"],
        "readback_compared": readback["compared_writes"] if readback else None,
        "template_integrity": validation["template_integrity"],
        "report": str(report_path),
    }, ensure_ascii=False, indent=1))
    return 0


def _v10_cell(entries: list, write: dict) -> str:
    """Original v10 cell of a carried-over write (same cell unless re-allocated)."""
    return write["cell"]


if __name__ == "__main__":
    raise SystemExit(main())
