"""v11 registration: body-row expansion, reproducible timestamps, post-map placement.

The registered v11 pair itself is built by ``scripts/build_mvp_template.py``
from the real customer workbook; these tests keep the same machinery honest
on a miniature workbook so regressions fail fast.
"""

import json
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from ai36_pdf.cable_kl import (  # noqa: E402
    CablePlacementError,
    controlled_cable_writes,
    kl_row_catalog,
    kl_sheets,
)
from ai36_pdf.template import (  # noqa: E402
    TemplateWriteError,
    derive_blank_template,
    export_workbook,
)
from ai36_pdf.v11_post_map import PlacementError, place_saved_v10_writes  # noqa: E402

SHEET = "ВЛ-0,4кВ"
KL_SHEETS = ("КЛ-0,4кВ", "КЛ-6-10кВ")


def build_mini_source(path: Path) -> Path:
    """Six-row ВЛ-0,4кВ block, КЛ blocks, three header rows where registered.

    Body cells carry a border like the customer workbook: a styled body cell
    survives the blank derivation, an unstyled one is dropped by openpyxl on
    save, which would collapse ``max_row`` and misrepresent the real object.
    """
    from openpyxl import Workbook
    from openpyxl.styles import Border, Side

    thin = Side(style="thin")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    workbook = Workbook()
    workbook.remove(workbook.active)
    layout = [
        (SHEET, 3, 6, 6),          # 3 header rows, 6 body rows (rows 4-9), 6 columns
        ("ВЛ-6-10кВ", 3, 6, 4),
        (KL_SHEETS[0], 2, 8, 4),   # 2 header rows, 8 body rows (rows 3-10)
        (KL_SHEETS[1], 2, 8, 4),
    ]
    for name, header_rows, body_rows, columns in layout:
        sheet = workbook.create_sheet(name)
        for row in range(1, header_rows + 1):
            for column in range(1, columns + 1):
                cell = sheet.cell(row, column, f"{name} шапка {row}/{column}")
                cell.border = border
        for row in range(header_rows + 1, header_rows + 1 + body_rows):
            sheet.row_dimensions[row].height = 20
            for column in range(1, columns + 1):
                cell = sheet.cell(row, column, f"{name} пример {row}/{column}")
                cell.border = border
    workbook.save(path)
    workbook.close()
    return path


def derive_mini(source: Path, blank: Path, *, extra: int = 0, template_id: str = "mini",
                inherit: bool = False, notes_capacity: int = 2048) -> dict:
    return derive_blank_template(
        source, blank, template_id=template_id,
        body_start_rows={name: 3 for name in KL_SHEETS},
        body_extra_rows={SHEET: extra},
        other_materials_sheets=[SHEET],
        notes_sheets=[SHEET],
        notes_layout="source_rows",
        notes_capacity=notes_capacity,
        inherit_source_timestamps=inherit,
    )


class BodyRowExpansionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._temporary = tempfile.TemporaryDirectory()
        cls.directory = Path(cls._temporary.name)
        cls.source = build_mini_source(cls.directory / "source.xlsx")

    @classmethod
    def tearDownClass(cls):
        cls._temporary.cleanup()

    def test_extra_rows_register_capacity_and_clone_style(self):
        blank = self.directory / "extra.xlsx"
        profile = derive_mini(self.source, blank, extra=6)
        sheet = profile["sheets"][SHEET]
        self.assertEqual(sheet["body_end_row"], 15)
        self.assertEqual(sheet["body_row_count"], 12)
        self.assertEqual(sheet["body_extra_rows"], 6)
        self.assertEqual(sheet["notes"]["engineering_body_end_row"], 15)
        self.assertEqual(sheet["notes"]["document_rows"][0], 16)
        allowed = set(sheet["allowed_write_cells"])
        self.assertIn("A10", allowed)       # appended engineering row
        self.assertIn("A15", allowed)
        self.assertNotIn("A16", allowed)    # Notes-only row, not engineering
        # appended rows are blank and clone the body row height
        from openpyxl import load_workbook

        book = load_workbook(blank)
        try:
            ws = book[SHEET]
            self.assertIsNone(ws["A10"].value)
            self.assertEqual(ws.row_dimensions[10].height,
                             ws.row_dimensions[4].height)
        finally:
            book.close()
        # unchanged sheets register the same geometry, without gaining rows
        for name in KL_SHEETS:
            kl = profile["sheets"][name]
            self.assertEqual(kl["body_extra_rows"], 0)
            self.assertEqual(kl["body_end_row"], 10)
            self.assertEqual(kl["body_row_count"], 8)

    def test_extra_rows_reject_merged_body(self):
        from openpyxl import load_workbook

        merged = self.directory / "merged.xlsx"
        from openpyxl import Workbook

        book = Workbook()
        book.remove(book.active)
        sheet = book.create_sheet(SHEET)
        for column in range(1, 4):
            sheet.cell(1, column, f"шапка {column}")
        for row in (2, 3):
            for column in range(1, 4):
                sheet.cell(row, column, f"шапка {row}/{column}")
        sheet.cell(4, 1, "первая строка")
        sheet.cell(4, 2, "объединена")
        sheet.merge_cells("A4:B4")
        book.save(merged)
        book.close()
        with self.assertRaises(ValueError):
            derive_blank_template(merged, self.directory / "merged-out.xlsx",
                                  body_extra_rows={SHEET: 2})

    def test_extra_rows_validation(self):
        with self.assertRaises(ValueError):
            derive_mini(self.source, self.directory / "negative.xlsx", extra=-1)
        with self.assertRaises(ValueError):
            derive_blank_template(
                self.source, self.directory / "bad-type.xlsx",
                body_start_rows={name: 3 for name in KL_SHEETS},
                body_extra_rows={SHEET: 1.5},
            )
        with self.assertRaises(ValueError):
            derive_blank_template(
                self.source, self.directory / "unknown-sheet.xlsx",
                body_extra_rows={"нет такой": 1},
            )


class ReproducibleTimestampsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._temporary = tempfile.TemporaryDirectory()
        cls.directory = Path(cls._temporary.name)
        cls.source = build_mini_source(cls.directory / "source.xlsx")

    @classmethod
    def tearDownClass(cls):
        cls._temporary.cleanup()

    def test_inherited_builds_are_byte_identical(self):
        first = derive_mini(self.source, self.directory / "first.xlsx",
                            extra=3, inherit=True)
        time.sleep(1.1)
        second = derive_mini(self.source, self.directory / "second.xlsx",
                             extra=3, inherit=True)
        self.assertEqual(first["blank_template_sha256"],
                         second["blank_template_sha256"])
        self.assertEqual(first, second)

        with zipfile.ZipFile(self.source) as archive:
            source_dates = {info.filename: info.date_time for info in archive.infolist()}
            source_core = archive.read("docProps/core.xml").decode("utf-8")
        with zipfile.ZipFile(self.directory / "first.xlsx") as archive:
            blank_dates = {info.filename: info.date_time for info in archive.infolist()}
            blank_core = archive.read("docProps/core.xml").decode("utf-8")
        import re

        for element in ("created", "modified"):
            match = re.search(
                rf"<dcterms:{element}[^>]*>[^<]*</dcterms:{element}>", source_core)
            self.assertIsNotNone(match)
            self.assertIn(match.group(0), blank_core)
        for name, date in blank_dates.items():
            self.assertEqual(date, source_dates.get(name, (1980, 1, 1, 0, 0, 0)))

    def test_default_build_keeps_the_clock_and_differs(self):
        derive_mini(self.source, self.directory / "clocked-a.xlsx", extra=2)
        time.sleep(1.1)
        derive_mini(self.source, self.directory / "clocked-b.xlsx", extra=2)
        import hashlib

        def digest(path):
            return hashlib.sha256(path.read_bytes()).hexdigest()
        self.assertNotEqual(digest(self.directory / "clocked-a.xlsx"),
                            digest(self.directory / "clocked-b.xlsx"))


class BuildScriptTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._temporary = tempfile.TemporaryDirectory()
        cls.directory = Path(cls._temporary.name)
        cls.source = build_mini_source(cls.directory / "source.xlsx")
        cls.baseline_profile = derive_mini(
            cls.source, cls.directory / "baseline.xlsx", template_id="mini_v10")
        (cls.directory / "baseline.profile.json").write_text(
            json.dumps(cls.baseline_profile, ensure_ascii=False, indent=1))

    @classmethod
    def tearDownClass(cls):
        cls._temporary.cleanup()

    def test_build_script_registers_reproducible_pair(self):
        outputs = {name: self.directory / name for name in
                   ("blank.xlsx", "profile.json", "manifest.json")}
        argv = [
            sys.executable, str(ROOT / "scripts" / "build_mvp_template.py"),
            "--source", str(self.source),
            "--baseline-profile", str(self.directory / "baseline.profile.json"),
            "--blank", str(outputs["blank.xlsx"]),
            "--profile", str(outputs["profile.json"]),
            "--manifest", str(outputs["manifest.json"]),
            "--vl04-body-rows", "12",
            "--template-id", "mini_v11",
        ]
        done = subprocess.run(argv, capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        profile = json.loads(outputs["profile.json"].read_text())
        self.assertEqual(profile["profile_id"], "mini_v11")
        self.assertEqual(profile["sheets"][SHEET]["body_row_count"], 12)
        import hashlib

        self.assertEqual(hashlib.sha256(outputs["blank.xlsx"].read_bytes()).hexdigest(),
                         profile["blank_template_sha256"])
        manifest = json.loads(outputs["manifest.json"].read_text())
        self.assertTrue(manifest["verification"]["reproducible_bytes"])
        self.assertTrue(manifest["verification"]["package_normalization"]
                        ["core_properties_inherited"])
        for name in KL_SHEETS:
            self.assertEqual(manifest["verification"]["sheets"][name]["status"],
                             "identical_to_v10")
        # a second external build reproduces the same bytes
        again = {name: self.directory / f"again-{name}" for name in
                 ("blank.xlsx", "profile.json", "manifest.json")}
        argv_again = argv + [
            "--blank", str(again["blank.xlsx"]),
            "--profile", str(again["profile.json"]),
            "--manifest", str(again["manifest.json"]),
        ]
        done_again = subprocess.run(argv_again, capture_output=True, text=True)
        self.assertEqual(done_again.returncode, 0, done_again.stdout + done_again.stderr)
        self.assertEqual(hashlib.sha256(again["blank.xlsx"].read_bytes()).hexdigest(),
                         profile["blank_template_sha256"])

    def test_build_script_refuses_to_overwrite(self):
        existing = self.directory / "existing.xlsx"
        existing.write_bytes(b"not a template")
        argv = [
            sys.executable, str(ROOT / "scripts" / "build_mvp_template.py"),
            "--source", str(self.source),
            "--baseline-profile", str(self.directory / "baseline.profile.json"),
            "--blank", str(existing),
            "--profile", str(self.directory / "never.json"),
            "--manifest", str(self.directory / "never-manifest.json"),
        ]
        done = subprocess.run(argv, capture_output=True, text=True)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("refusing to overwrite", done.stderr + done.stdout)


class PostMapPlacementTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._temporary = tempfile.TemporaryDirectory()
        cls.directory = Path(cls._temporary.name)
        cls.source = build_mini_source(cls.directory / "source.xlsx")
        cls.v10 = derive_mini(cls.source, cls.directory / "v10.xlsx",
                              template_id="mini_v10")
        cls.v11 = derive_mini(cls.source, cls.directory / "v11.xlsx",
                              template_id="mini_v11", extra=6)
        cls.notes_column = cls.v10["sheets"][SHEET]["notes"]["column"]

    @classmethod
    def tearDownClass(cls):
        cls._temporary.cleanup()

    def entry(self, cell, row, role, *, field_key="support.object_kind",
              value="опора", entity="support:1", sheet=SHEET):
        return {"sheet": sheet, "cell": cell, "row": row, "row_role": role,
                "field_key": field_key, "value": value, "entity_id": entity,
                "fact_id": f"fact:{cell}",
                "row_entity_id": entity if role != "document_notes" else None}

    def test_engineering_rows_keep_cells_and_notes_move(self):
        column = self.notes_column
        entries = [
            self.entry("B5", 5, "support"),
            self.entry("B6", 6, "support", entity="support:2"),
            self.entry("F9", 9, "conductor", field_key="conductor.mark",
                       value="СИП", entity="line:1"),
            self.entry(f"{column}5", 5, "parent_notes", field_key="review.notes",
                       value="заметка на опоре", entity="support:1"),
            self.entry(f"{column}10", 10, "document_notes", field_key="review.notes",
                       value="нота 1", entity=None),
            self.entry(f"{column}11", 11, "document_notes", field_key="review.notes",
                       value="нота 2", entity=None),
        ]
        placed = place_saved_v10_writes(entries, self.v10, self.v11)
        report = placed["report"]
        self.assertEqual(report["placement"]["engineering_writes_kept"], 3)
        self.assertEqual(report["placement"]["parent_notes_writes_kept"], 1)
        self.assertEqual(report["placement"]["document_notes_writes_reallocated"], 2)
        by_role = {write["row_role"] + write["cell"]: write for write in placed["writes"]}
        self.assertEqual(by_role["support" + "B5"]["cell"], "B5")
        # v10 Notes rows 10+ became engineering body rows in v11: the saved
        # notes must never be copied there verbatim.
        document = sorted((write["v10_row"], write["row"]) for write in placed["writes"]
                          if write.get("v10_row"))
        self.assertEqual(document, [(10, 16), (11, 17)])
        # the standard exporter accepts the placement and re-checks integrity
        result = export_workbook(self.directory / "v11.xlsx",
                                 self.directory / "placed.xlsx",
                                 self.v11, writes=placed["writes"])
        self.assertEqual(result["validation_report"]["template_integrity"], "passed")

    def test_engineering_row_beyond_v10_body_is_rejected(self):
        entries = [self.entry("B10", 10, "support")]
        with self.assertRaises(PlacementError):
            place_saved_v10_writes(entries, self.v10, self.v11)

    def test_header_change_is_rejected(self):
        tampered = json.loads(json.dumps(self.v11))
        tampered["sheets"][SHEET]["header_paths"]["B"] = "другой заголовок"
        entries = [self.entry("B5", 5, "support")]
        with self.assertRaises(PlacementError):
            place_saved_v10_writes(entries, self.v10, tampered)

    def test_v10_forbidden_cell_is_rejected(self):
        entries = [self.entry("A2", 2, "support")]   # header row of the mini sheet
        with self.assertRaises(PlacementError):
            place_saved_v10_writes(entries, self.v10, self.v11)

    def test_document_note_outside_v10_block_is_rejected(self):
        entries = [self.entry(f"{self.notes_column}9", 9, "document_notes",
                              field_key="review.notes", value="нота", entity=None)]
        with self.assertRaises(PlacementError):
            place_saved_v10_writes(entries, self.v10, self.v11)

    def test_parent_note_must_follow_its_entity(self):
        entries = [
            self.entry("B5", 5, "support", entity="support:1"),
            self.entry(f"{self.notes_column}6", 6, "parent_notes",
                       field_key="review.notes", value="заметка",
                       entity="support:1"),
        ]
        with self.assertRaises(PlacementError):
            place_saved_v10_writes(entries, self.v10, self.v11)


class CableKlTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._temporary = tempfile.TemporaryDirectory()
        cls.directory = Path(cls._temporary.name)
        cls.source = build_mini_source(cls.directory / "source.xlsx")
        cls.profile = derive_mini(cls.source, cls.directory / "blank.xlsx",
                                   template_id="mini_cable")

    @classmethod
    def tearDownClass(cls):
        cls._temporary.cleanup()

    def test_catalog_and_controlled_writes_follow_the_profile(self):
        self.assertEqual(kl_sheets(self.profile), list(KL_SHEETS))
        for sheet in KL_SHEETS:
            catalog = kl_row_catalog(self.profile, sheet)
            self.assertTrue(catalog)
            for item in catalog:
                self.assertIn(f"{item['column']}3",
                              self.profile["sheets"][sheet]["allowed_write_cells"])
        writes = controlled_cable_writes(self.profile, KL_SHEETS[0], rows=2)
        self.assertEqual(len(writes), 2 * len(kl_row_catalog(self.profile, KL_SHEETS[0])))
        for write in writes:
            self.assertIn("кл-тест", write["value"])
            self.assertIn(self.profile["sheets"][KL_SHEETS[0]]["body_start_row"],
                          range(3, 5))

    def test_controlled_export_passes_the_standard_checks(self):
        from ai36_pdf.cable_kl import controlled_kl_export

        result = controlled_kl_export(self.profile, str(self.directory / "blank.xlsx"),
                                      str(self.directory / "kl.xlsx"), rows_per_sheet=2)
        self.assertEqual(result["validation_report"]["template_integrity"], "passed")
        self.assertEqual(set(result["sheets"]), set(KL_SHEETS))

    def test_rows_beyond_registered_body_are_refused(self):
        with self.assertRaises(CablePlacementError):
            controlled_cable_writes(self.profile, KL_SHEETS[0], rows=9)
        with self.assertRaises(CablePlacementError):
            controlled_cable_writes(self.profile, "ВЛ-0,4кВ", rows=1)


class RegisteredPairTests(unittest.TestCase):
    """Skipped unless the real registered v10/v11 pair is present."""

    @classmethod
    def setUpClass(cls):
        cls.v10_blank = ROOT / "artifacts/templates/canonical_blank.v10.xlsx"
        cls.v10_profile = ROOT / "artifacts/templates/canonical_template_profile.v10.json"
        cls.v11_blank = ROOT / "artifacts/templates/canonical_blank.v11.xlsx"
        cls.v11_profile = ROOT / "artifacts/templates/canonical_template_profile.v11.json"

    def test_registered_pair_is_self_consistent(self):
        for blank, profile_path in ((self.v10_blank, self.v10_profile),
                                    (self.v11_blank, self.v11_profile)):
            if not (blank.is_file() and profile_path.is_file()):
                self.skipTest("registered pair not present in this checkout")
            import hashlib

            profile = json.loads(profile_path.read_text())
            self.assertEqual(hashlib.sha256(blank.read_bytes()).hexdigest(),
                             profile["blank_template_sha256"])

    def test_v11_keeps_the_v10_kl_state(self):
        if not (self.v11_profile.is_file() and self.v10_profile.is_file()):
            self.skipTest("registered profiles not present in this checkout")
        v10 = json.loads(self.v10_profile.read_text())
        v11 = json.loads(self.v11_profile.read_text())
        for sheet in KL_SHEETS:
            for key in ("header_rows", "header_paths", "body_start_row",
                        "max_row", "max_column", "material_slot_groups",
                        "allowed_write_cells"):
                self.assertEqual(v10["sheets"][sheet][key], v11["sheets"][sheet][key])
        self.assertEqual(v11["sheets"][SHEET]["body_end_row"], 123)
        self.assertEqual(v11["sheets"][SHEET]["body_row_count"], 120)
        self.assertEqual(v11["sheets"][SHEET]["notes"]["document_rows"][0], 124)


if __name__ == "__main__":
    unittest.main()
