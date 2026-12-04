import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font

from ai36_pdf.template import (
    UnknownTemplateError,
    TemplateWriteError,
    derive_blank_template,
    export_workbook,
    inherit_parent_rows,
)
from ai36_pdf.validation import require_valid


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def make_workbook(path: Path) -> None:
    workbook = Workbook()
    sheet = workbook.active
    assert sheet is not None
    sheet.title = "ВЛ-6-10кВ"
    sheet.freeze_panes = "B4"
    sheet.merge_cells("A1:A2")
    sheet.merge_cells("B1:C1")
    sheet["A1"] = "№"
    sheet["B1"] = "Линия"
    sheet["B2"] = "Наименование"
    sheet["C2"] = "Материалы"
    sheet["C3"] = "Марка"
    sheet.merge_cells("F2:G2")
    sheet.merge_cells("H2:I2")
    sheet["F2"] = "Арматура соединительная"
    sheet["F3"] = "Марка"
    sheet["G3"] = "Количество"
    sheet["H2"] = "Арматура соединительная"
    sheet["H3"] = "Марка"
    sheet["I3"] = "Количество"
    sheet["B4"] = "parent"
    sheet["C4"] = "component"
    for coordinate in ("B3", "C3", "B4", "C4"):
        sheet[coordinate].font = Font(name="Calibri")
    sheet.column_dimensions["B"].width = 22
    sheet.row_dimensions[1].height = 30
    sheet["A1"].font = Font(bold=True)
    workbook.save(path)


class TemplateTests(unittest.TestCase):
    def test_canonical_v5_profile_preserves_source_headers_and_registers_real_slots(self):
        root = Path(__file__).resolve().parents[1]
        source = root / "Приложение_1_к_БТ_структура_данных_по_объекту_строительства_реконструкции.xlsx"
        blank = root / "artifacts/templates/canonical_blank.v5.xlsx"
        profile_path = root / "artifacts/templates/canonical_template_profile.v5.json"
        if not source.is_file():
            self.skipTest(f'local fixture unavailable: {source}')
        source_hash_before = digest(source)
        profile = json.loads(profile_path.read_text(encoding="utf-8"))
        require_valid("template_profile", profile)

        self.assertEqual(source_hash_before, profile["source_workbook_sha256"])
        self.assertEqual(source_hash_before, digest(source))
        sheet04 = profile["sheets"]["ВЛ-0,4кВ"]
        self.assertEqual(sheet04["header_rows"], [1, 2, 3])
        self.assertEqual(sheet04["body_start_row"], 4)
        connection = next(g for g in sheet04["material_slot_groups"]
                          if g["category_name"].startswith("Арматура соединительная"))
        self.assertEqual(
            [(s["mark_column"], s["quantity_column"]) for s in connection["slots"]],
            [("AL", "AM"), ("AN", "AO")],
        )
        sheet610 = profile["sheets"]["ВЛ-6-10кВ"]
        fastening = next(g for g in sheet610["material_slot_groups"]
                         if g["category_name"].startswith("Характеристики строящегося/реконструируемого объекта / Арматура крепежная"))
        self.assertEqual(
            [(s["mark_column"], s["quantity_column"]) for s in fastening["slots"]],
            [("AP", "AQ")],
        )

        workbook = load_workbook(blank, data_only=False)
        try:
            self.assertEqual(workbook["ВЛ-0,4кВ"]["AL3"].value, "марка")
            self.assertEqual(workbook["ВЛ-0,4кВ"]["AM3"].value, "количество")
            self.assertEqual(workbook["ВЛ-6-10кВ"]["AP3"].value, "Марка")
            self.assertEqual(workbook["ВЛ-6-10кВ"]["AQ3"].value, "количество")
        finally:
            workbook.close()

    def test_material_headers_register_repeated_mark_quantity_slots(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "source.xlsx"
            blank = Path(tmp) / "blank.xlsx"
            make_workbook(source)

            profile = derive_blank_template(source, blank, body_start_row=4)
            require_valid("template_profile", profile)
            groups = profile["sheets"]["ВЛ-6-10кВ"]["material_slot_groups"]
            self.assertEqual(len(groups), 1)
            group = next(item for item in groups if item["category_name"] == "Арматура соединительная")

            self.assertEqual(len(group["slots"]), 2)
            self.assertEqual(
                [(item["mark_column"], item["quantity_column"]) for item in group["slots"]],
                [("F", "G"), ("H", "I")],
            )
            self.assertEqual([item["slot_number"] for item in group["slots"]], [1, 2])

    def test_blank_template_preserves_headers_and_clears_only_body_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "source.xlsx"
            blank = root / "blank.xlsx"
            make_workbook(source)
            before = digest(source)

            profile = derive_blank_template(source, blank)

            self.assertEqual(digest(source), before)
            self.assertEqual(profile["source_workbook_sha256"], before)
            self.assertEqual(profile["blank_template_sha256"], digest(blank))
            workbook = load_workbook(blank, data_only=False)
            sheet = workbook["ВЛ-6-10кВ"]
            self.assertEqual(sheet["A1"].value, "№")
            self.assertEqual(sheet["B2"].value, "Наименование")
            self.assertIsNone(sheet["B3"].value)
            self.assertIsNone(sheet["C4"].value)
            self.assertEqual(str(sheet.freeze_panes), "B4")
            self.assertEqual(profile["sheets"]["ВЛ-6-10кВ"]["header_rows"], [1, 2, 3])
            self.assertEqual(sheet["C3"].value, "Марка")
            self.assertNotIn("C3", profile["sheets"]["ВЛ-6-10кВ"]["allowed_write_cells"])
            self.assertNotIn("A1", profile["sheets"]["ВЛ-6-10кВ"]["allowed_write_cells"])

    def test_three_header_rows_are_preserved_and_not_writable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "source.xlsx"
            blank = root / "blank.xlsx"
            output = root / "filled.xlsx"
            make_workbook(source)

            profile = derive_blank_template(source, blank, body_start_row=4)
            sheet_profile = profile["sheets"]["ВЛ-6-10кВ"]

            self.assertEqual(sheet_profile["header_rows"], [1, 2, 3])
            self.assertIn("Марка", sheet_profile["header_paths"]["C"])
            self.assertNotIn("C3", sheet_profile["allowed_write_cells"])
            self.assertIn("B4", sheet_profile["allowed_write_cells"])
            workbook = load_workbook(blank, data_only=False)
            self.assertEqual(workbook["ВЛ-6-10кВ"]["C3"].value, "Марка")
            workbook.close()

            with self.assertRaises(TemplateWriteError):
                export_workbook(
                    blank,
                    output,
                    profile,
                    writes=[{"sheet": "ВЛ-6-10кВ", "cell": "C3", "value": "overwrite header"}],
                )

    def test_export_writes_allowed_body_cell_and_reports_exact_diff(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "source.xlsx"
            blank = root / "blank.xlsx"
            output = root / "filled.xlsx"
            make_workbook(source)
            profile = derive_blank_template(source, blank)

            result = export_workbook(
                blank,
                output,
                profile,
                writes=[
                    {
                        "fact_id": "fact-1",
                        "entity_id": "line-1",
                        "row": 4,
                        "row_role": "line_parent",
                        "field_key": "line.name",
                        "sheet": "ВЛ-6-10кВ",
                        "cell": "B4",
                        "semantic_header_path": "Линия / Наименование",
                        "value": "new value",
                    }
                ],
            )

            self.assertEqual(result["validation_report"]["unexpected_changed_cells"], [])
            self.assertEqual(result["validation_report"]["changed_cells"], ["ВЛ-6-10кВ!B4"])
            self.assertEqual(result["mapping_trace"][0]["cell"], "ВЛ-6-10кВ!B4")
            self.assertEqual(load_workbook(output)["ВЛ-6-10кВ"]["B4"].value, "new value")
            self.assertIsNone(load_workbook(blank)["ВЛ-6-10кВ"]["B4"].value)

    def test_unknown_template_hash_blocks_export(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "source.xlsx"
            blank = root / "blank.xlsx"
            tampered = root / "tampered.xlsx"
            output = root / "filled.xlsx"
            make_workbook(source)
            profile = derive_blank_template(source, blank)
            tampered.write_bytes(blank.read_bytes())
            workbook = load_workbook(tampered)
            workbook["ВЛ-6-10кВ"]["B4"] = "tampered"
            workbook.save(tampered)

            with self.assertRaises(UnknownTemplateError):
                export_workbook(tampered, output, profile, writes=[])

    def test_header_write_is_rejected_even_if_cell_is_in_workbook(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "source.xlsx"
            blank = root / "blank.xlsx"
            output = root / "filled.xlsx"
            make_workbook(source)
            profile = derive_blank_template(source, blank)

            with self.assertRaises(TemplateWriteError):
                export_workbook(
                    blank,
                    output,
                    profile,
                    writes=[
                        {
                            "sheet": "ВЛ-6-10кВ",
                            "cell": "A1",
                            "value": "must not write",
                        }
                    ],
                )

    def test_continuation_rows_inherit_the_last_explicit_parent(self):
        rows = inherit_parent_rows(
            [
                {"row": 13, "entity_id": "support-108", "row_role": "parent"},
                {"row": 14, "entity_id": None, "row_role": "continuation"},
                {"row": 15, "entity_id": None, "row_role": "continuation"},
                {"row": 16, "entity_id": "support-155", "row_role": "parent"},
                {"row": 17, "entity_id": None, "row_role": "continuation"},
            ]
        )

        self.assertEqual(
            [row["parent_entity_id"] for row in rows],
            ["support-108", "support-108", "support-108", "support-155", "support-155"],
        )


if __name__ == "__main__":
    unittest.main()
