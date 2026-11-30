#!/usr/bin/env python
"""Build the registered MVP v11 blank + profile pair.

Why this version exists
-----------------------
The customer workbook carries six engineering rows per sheet for ``ВЛ-0,4кВ``
(rows 4-9). Those six rows are the sample block the customer typed, not a
declared limit of the receiving system: no requirement document in this
repository states a row count, and the same workbook already carries 66 body
rows on ``ВЛ-6-10кВ``. A real 0,4 kV project with seven supports (7161382)
therefore exceeded the block and was reported as ``ROW_CAPACITY_EXCEEDED``.

v11 keeps every header, unit, merge, column width and formula of the customer
workbook and appends writable body rows to ``ВЛ-0,4кВ`` only. The pair is
derived from the immutable customer workbook rather than from another
derivative, because ``source_workbook_sha256`` is the scope key of the
confirmed template decisions in ``artifacts/rules/customer_decisions.v1.json``;
replacing that hash would silently drop them.

The script is self-checking: it verifies the source hash against the registered
baseline profile, builds the pair twice and compares the bytes, proves that
every other sheet is structurally identical to the registered v10 snapshot,
and verifies that the saved blank inherited the customer workbook's package
timestamps instead of the build clock (that inheritance is what makes the
reproducibility gate meaningful rather than a weakened check).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from ai36_pdf.template import derive_blank_template  # noqa: E402

SOURCE_NAME = (
    "Приложение_1_к_БТ_структура_данных_по_объекту_строительства_реконструкции.xlsx"
)
SHEET = "ВЛ-0,4кВ"
TEMPLATE_ID = "mvp_v11_vl04_body_rows_120"
NOTES_CAPACITY = 2048
BODY_START_ROWS = {"КЛ-0,4кВ": 3, "КЛ-6-10кВ": 3}
CORE_PART = "docProps/core.xml"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build(source: Path, blank: Path, *, body_rows: int, template_id: str) -> dict:
    original_body_rows = 6  # rows 4-9 in the customer workbook
    extra = body_rows - original_body_rows
    if extra < 0:
        raise SystemExit("ВЛ-0,4кВ body rows must be at least the six customer rows")
    return derive_blank_template(
        source,
        blank,
        template_id=template_id,
        body_start_rows=dict(BODY_START_ROWS),
        body_extra_rows={SHEET: extra},
        other_materials_sheets=[SHEET],
        notes_sheets=[SHEET],
        notes_layout="source_rows",
        notes_capacity=NOTES_CAPACITY,
        inherit_source_timestamps=True,
    )


def support_capacity(sheet_profile: dict) -> int:
    """Writable support anchors for the flat ВЛ-0,4кВ grid.

    Mirrors the planner rule for sheets without registered support rows: an
    anchor needs writable N, O and P cells, and the last free row is reserved
    for the conductor line. The value is reported, never written into Excel.
    """
    allowed = set(sheet_profile["allowed_write_cells"])
    rows = sorted(
        int(cell[1:])
        for cell in allowed
        if cell[:1] == "O"
        and cell[1:].isdigit()
        and int(cell[1:]) > sheet_profile["body_start_row"]
        and f"N{cell[1:]}" in allowed
        and f"P{cell[1:]}" in allowed
    )
    return max(0, len(rows) - 1)


def registered_body_end(sheet: dict) -> int:
    """Engineering body end row for any registered profile generation."""
    explicit = sheet.get("body_end_row")
    if explicit is not None:
        return int(explicit)
    notes = sheet.get("notes") or {}
    return int(notes.get("engineering_body_end_row") or sheet["max_row"])


# ``style_id`` is an index into this workbook's own cellXfs table. v10 was
# derived through the v9 blank chain and v11 derives straight from the
# customer workbook, so the indices are renumbered while every visible style
# attribute stays identical. Compare the content; report the renumbering.
STYLE_CONTENT_KEYS = ("number_format", "font", "fill", "border", "alignment", "protection")


def snapshot_matches(v11_snapshot: dict, v10_snapshot: dict) -> tuple[bool, int]:
    """Compare integrity snapshots; header styles by content, not by index."""
    if set(v11_snapshot) != set(v10_snapshot):
        return False, 0
    style_id_deltas = 0
    for key in v11_snapshot:
        if key == "header_styles":
            for row11, row10 in zip(v11_snapshot[key], v10_snapshot[key]):
                for cell11, cell10 in zip(row11, row10):
                    if any(cell11[attribute] != cell10[attribute]
                           for attribute in STYLE_CONTENT_KEYS):
                        return False, 0
                    if cell11["style_id"] != cell10["style_id"]:
                        style_id_deltas += 1
            continue
        if v11_snapshot[key] != v10_snapshot[key]:
            return False, 0
    return True, style_id_deltas


def verify_package_inheritance(source: Path, blank: Path) -> dict:
    """Read-only check: the blank package carries the source timestamps."""
    with zipfile.ZipFile(source) as archive:
        source_dates = {info.filename: info.date_time for info in archive.infolist()}
        source_core = archive.read(CORE_PART).decode("utf-8")
    with zipfile.ZipFile(blank) as archive:
        blank_dates = {info.filename: info.date_time for info in archive.infolist()}
        blank_core = archive.read(CORE_PART).decode("utf-8")
    epoch_entries = sorted(
        name for name, date in blank_dates.items() if name not in source_dates
    )
    for name, date in blank_dates.items():
        expected = source_dates.get(name)
        if expected is None:
            if date != (1980, 1, 1, 0, 0, 0):
                raise SystemExit(f"part {name} has no source date and is not pinned to the epoch")
            continue
        if date != expected:
            raise SystemExit(f"part {name} keeps the build clock instead of the source date")
    import re

    for element in ("created", "modified"):
        source_match = re.search(rf"<dcterms:{element}[^>]*>[^<]*</dcterms:{element}>", source_core)
        blank_match = re.search(rf"<dcterms:{element}[^>]*>[^<]*</dcterms:{element}>", blank_core)
        if not source_match or not blank_match or blank_match.group(0) != source_match.group(0):
            raise SystemExit(f"blank dcterms:{element} was not inherited from the source workbook")
    return {
        "core_properties_inherited": True,
        "entries": len(blank_dates),
        "entries_with_inherited_dates": len(blank_dates) - len(epoch_entries),
        "entries_at_fixed_epoch": epoch_entries,
    }


def compare_with_baseline(profile: dict, baseline: dict) -> dict:
    """Assert v11 changes only the ВЛ-0,4кВ body extent."""
    report: dict[str, dict] = {}
    if profile["source_workbook_sha256"] != baseline["source_workbook_sha256"]:
        raise SystemExit("v11 must keep the customer workbook as its source")
    if profile["sheets"].keys() != baseline["sheets"].keys():
        raise SystemExit("v11 must keep the registered sheet set")
    v11_snapshot = profile["integrity_snapshot"]["sheets"]
    v10_snapshot = baseline["integrity_snapshot"]["sheets"]
    for name, sheet in profile["sheets"].items():
        base = baseline["sheets"][name]
        if name != SHEET:
            # v10 sheets carry no body_end_row registration; v11 registers it
            # on every sheet. Every key the baseline registers must be carried
            # over verbatim, and the new registration must describe the same
            # geometry the baseline already proves.
            for key, value in base.items():
                if sheet.get(key) != value:
                    raise SystemExit(f"sheet {name} must stay structurally identical to v10 ({key})")
            expected_end = registered_body_end(base)
            if sheet["body_end_row"] != expected_end:
                raise SystemExit(f"sheet {name} body_end_row must match the registered v10 geometry")
            if sheet["body_row_count"] != expected_end - base["body_start_row"] + 1:
                raise SystemExit(f"sheet {name} body_row_count must match the registered v10 geometry")
            if sheet["body_extra_rows"] != 0:
                raise SystemExit(f"sheet {name} must not gain body rows")
            matches, style_id_deltas = snapshot_matches(v11_snapshot[name], v10_snapshot[name])
            if not matches:
                raise SystemExit(f"sheet {name} snapshot changed")
            report[name] = {
                "status": "identical_to_v10",
                "body_row_count": sheet["body_row_count"],
                "body_end_row": sheet["body_end_row"],
                "header_style_id_renumbered": style_id_deltas,
            }
            continue
        for key in ("header_rows", "header_paths", "max_column", "material_slot_groups",
                    "body_start_row"):
            if sheet[key] != base[key]:
                raise SystemExit(f"{SHEET} {key} must stay identical to v10")
        for key in ("header_values", "column_dimensions",
                    "merged_ranges", "freeze_panes"):
            if v11_snapshot[name][key] != v10_snapshot[name][key]:
                raise SystemExit(f"{SHEET} {key} must stay identical to v10")
        matches, style_id_deltas = snapshot_matches(
            {"header_styles": v11_snapshot[name]["header_styles"]},
            {"header_styles": v10_snapshot[name]["header_styles"]},
        )
        if not matches:
            raise SystemExit(f"{SHEET} header style content must stay identical to v10")
        base_end = registered_body_end(base)
        base_count = base.get("body_row_count") or (base_end - base["body_start_row"] + 1)
        for row in range(1, base_end + 1):
            if v11_snapshot[name]["row_dimensions"].get(str(row)) != \
                    v10_snapshot[name]["row_dimensions"].get(str(row)):
                raise SystemExit(f"{SHEET} row {row} geometry must stay identical to v10")
        if sheet["body_row_count"] <= base_count:
            raise SystemExit(f"{SHEET} must gain body rows")
        style_rows = {
            v11_snapshot[name]["row_dimensions"].get(str(row), {}).get("height")
            for row in range(sheet["body_start_row"], sheet["body_end_row"] + 1)
        }
        if len(style_rows) != 1:
            raise SystemExit(f"{SHEET} appended rows must copy one body row height")
        v10_notes = base.get("notes") or {}
        v11_notes = sheet.get("notes") or {}
        for key in ("column", "row_role", "max_cell_characters", "entry_layout"):
            if v11_notes.get(key) != v10_notes.get(key):
                raise SystemExit(f"{SHEET} notes {key} must stay identical to v10")
        if not v11_notes or v11_notes.get("engineering_body_end_row") != sheet["body_end_row"]:
            raise SystemExit(f"{SHEET} notes must follow the expanded engineering body")
        expected_document_rows = list(range(
            sheet["body_end_row"] + 1,
            sheet["body_end_row"] + 1 + len(v10_notes.get("document_rows") or ()),
        ))
        if v11_notes.get("document_rows") != expected_document_rows:
            raise SystemExit(f"{SHEET} notes document rows must start after the expanded body")
        report[name] = {
            "status": "body_expanded",
            "body_row_count_before": base_count,
            "body_row_count": sheet["body_row_count"],
            "body_end_row": sheet["body_end_row"],
            "support_anchors": support_capacity(sheet),
            "support_anchors_before": support_capacity(base),
            "header_style_id_renumbered": style_id_deltas,
            "notes_rows": (
                sheet["notes"]["document_rows"][0], sheet["notes"]["document_rows"][-1]
            ) if sheet.get("notes") else None,
        }
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--source", default=str(ROOT / SOURCE_NAME))
    parser.add_argument("--baseline-profile",
                        default=str(ROOT / "artifacts/templates/canonical_template_profile.v10.json"))
    parser.add_argument("--blank", default=str(ROOT / "artifacts/templates/canonical_blank.v11.xlsx"))
    parser.add_argument("--profile", default=str(ROOT / "artifacts/templates/canonical_template_profile.v11.json"))
    parser.add_argument("--manifest", default=str(ROOT / "artifacts/templates/mvp_v11.manifest.json"))
    parser.add_argument("--vl04-body-rows", type=int, default=120)
    parser.add_argument("--template-id", default=TEMPLATE_ID)
    args = parser.parse_args(argv)

    source = Path(args.source).expanduser().resolve()
    blank = Path(args.blank).expanduser().resolve()
    profile_path = Path(args.profile).expanduser().resolve()
    manifest_path = Path(args.manifest).expanduser().resolve()
    baseline_path = Path(args.baseline_profile).expanduser().resolve()
    for path in (blank, profile_path, manifest_path):
        if path.exists():
            raise SystemExit(f"refusing to overwrite {path}")

    baseline = json.loads(baseline_path.read_text())
    source_hash = sha256(source)
    if source_hash != baseline["source_workbook_sha256"]:
        raise SystemExit(
            "source workbook is not the registered customer workbook; "
            f"{source_hash} != {baseline['source_workbook_sha256']}"
        )
    baseline_body_rows = registered_body_end(baseline["sheets"][SHEET]) \
        - baseline["sheets"][SHEET]["body_start_row"] + 1
    if baseline_body_rows != 6:
        raise SystemExit(
            "the registered v10 ВЛ-0,4кВ body block is no longer six rows; "
            f"update the build parameters (registered: {baseline_body_rows})"
        )

    with tempfile.TemporaryDirectory() as first, tempfile.TemporaryDirectory() as second:
        builds = []
        for directory in (first, second):
            candidate = Path(directory) / "blank.xlsx"
            profile = build(source, candidate, body_rows=args.vl04_body_rows,
                            template_id=args.template_id)
            builds.append((sha256(candidate), profile))
        if builds[0][0] != builds[1][0] or builds[0][1] != builds[1][1]:
            raise SystemExit("template build is not reproducible")
    blank_sha, profile = builds[0]

    report = compare_with_baseline(profile, baseline)
    if sha256(source) != source_hash:
        raise SystemExit("customer workbook changed during the build")

    blank.parent.mkdir(parents=True, exist_ok=True)
    profile_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    build(source, blank, body_rows=args.vl04_body_rows, template_id=args.template_id)
    if sha256(blank) != blank_sha:
        raise SystemExit("final blank differs from the verified build")
    if profile["blank_template_sha256"] != blank_sha:
        raise SystemExit("profile does not register the produced blank")
    package_check = verify_package_inheritance(source, blank)
    profile_path.write_text(json.dumps(profile, ensure_ascii=False, indent=1) + "\n")

    manifest = {
        "schema_version": "1.0.0",
        "purpose": "ВЛ-0,4кВ engineering row capacity, customer structure preserved",
        "inputs": {
            "source_workbook": {"path": str(source), "sha256": source_hash},
            "baseline_profile": {"path": str(baseline_path), "sha256": sha256(baseline_path)},
            "body_start_rows": BODY_START_ROWS,
        },
        "parameters": {
            "template_id": args.template_id,
            "vl04_body_rows": args.vl04_body_rows,
            "notes_sheets": [SHEET],
            "notes_layout": "source_rows",
            "notes_capacity": NOTES_CAPACITY,
            "other_materials_sheets": [SHEET],
            "appended_row_style_source": "first body row",
        },
        "outputs": {
            "blank": {"path": str(blank), "sha256": sha256(blank)},
            "profile": {"path": str(profile_path), "sha256": sha256(profile_path)},
        },
        "verification": {
            "reproducible_bytes": True,
            "source_unchanged": True,
            "source_workbook_sha256_kept": profile["source_workbook_sha256"] == source_hash,
            "package_normalization": package_check,
            "sheets": report,
        },
        "limits": [
            "ВЛ-0,4кВ capacity is a template property, not a customer requirement: "
            "no requirement document registers a row count.",
            "КЛ sheets keep their registered v10 body block (rows 3-10); no real cable "
            "project is available in this repository besides the quarantined 7162110 "
            "delivery, which was not read and not used for setup.",
        ],
    }
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=1) + "\n")

    print(json.dumps({
        "blank": str(blank), "blank_sha256": manifest["outputs"]["blank"]["sha256"],
        "profile": str(profile_path), "manifest": str(manifest_path),
        "vl04_body_rows": args.vl04_body_rows,
        "vl04_support_anchors": report[SHEET]["support_anchors"],
    }, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
