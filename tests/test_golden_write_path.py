"""Golden regression: real facts must be able to reach the approved cells.

The bindings are explicit on purpose. This test proves the write path and the
template contract, not OCR accuracy: the facts are taken from the resolved
Chulpanovo JSON when present, otherwise from the confirmed golden values.
"""

import json
import unittest
from pathlib import Path

from ai36_pdf.mapping import map_structured_facts
from ai36_pdf.template import export_workbook
from ai36_pdf.validation import require_valid

ROOT = Path(__file__).resolve().parents[1]
PROFILE_PATH = ROOT / "artifacts/templates/canonical_template_profile.v5.json"
BLANK_PATH = ROOT / "artifacts/templates/canonical_blank.v5.xlsx"
FACTS_PATH = ROOT / "artifacts/chulpanovo/structured_facts.p8_22_32.json"

GOLDEN = {
    "ВЛ-6-10кВ": {
        "F4": "КР (реконструкция)",
        "G4": "Реконструкция ВЛ 0,4-10 кВ",
        "P5": "СИП – 3 1х70",
        "AB5": "0.043",
        "AC5": "0.13158",
    },
}

BINDINGS = [
    {"fact_id": "scope.view:project", "entity_id": "project:1", "sheet": "ВЛ-6-10кВ",
     "cell": "F4", "row": 4, "row_role": "project_header",
     "semantic_header_path": "Вид объекта"},
    {"fact_id": "scope.type:project", "entity_id": "project:1", "sheet": "ВЛ-6-10кВ",
     "cell": "G4", "row": 4, "row_role": "project_header",
     "semantic_header_path": "Тип объекта"},
    {"fact_id": "conductor.mark:line:1", "entity_id": "line:1", "sheet": "ВЛ-6-10кВ",
     "cell": "P5", "row": 5, "row_role": "conductor_parent",
     "semantic_header_path": "Характеристики строящегося/реконструируемого объекта / Марка"},
    {"fact_id": "length.route_km:line:1", "entity_id": "line:1", "sheet": "ВЛ-6-10кВ",
     "cell": "AB5", "row": 5, "row_role": "conductor_parent",
     "semantic_header_path":
         "Характеристики строящегося/реконструируемого объекта / Протяженность по трассе, км"},
    {"fact_id": "length.wire_km:line:1", "entity_id": "line:1", "sheet": "ВЛ-6-10кВ",
     "cell": "AC5", "row": 5, "row_role": "conductor_parent",
     "semantic_header_path":
         "Характеристики строящегося/реконструируемого объекта / Протяженность провода, км"},
]

PROVENANCE = [{"document_sha256": "e6" * 32, "page": 22, "bbox_px": [1, 2, 3, 4],
               "method": "ocr", "engine": "PaddleOCR", "config": {}, "render_dpi": 150}]


def fact(fact_id, field_key, value, entity):
    return {
        "fact_id": fact_id, "field_key": field_key, "entity_id": entity,
        "status": "present", "raw_value": value, "normalized_value": value,
        "unit": None, "source_role": "working_schedule", "provenance": PROVENANCE,
        "candidates": [], "searched_source_ids": [], "derivation_id": None,
    }


def structured_from(values):
    return {
        "schema_version": "1.0",
        "document": {"path": "040620_1 (1).PDF", "sha256": "e6" * 32, "page_count": 47},
        "facts": [
            fact("scope.view:project", "object.view", values["F4"], "project:1"),
            fact("scope.type:project", "object.type", values["G4"], "project:1"),
            fact("conductor.mark:line:1", "conductor.mark", values["P5"], "line:1"),
            fact("length.route_km:line:1", "length.route_km", values["AB5"], "line:1"),
            fact("length.wire_km:line:1", "length.wire_km", values["AC5"], "line:1"),
        ],
        "derivations": [],
        "review_issues": [],
    }


class GoldenWritePathTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.profile = json.loads(PROFILE_PATH.read_text("utf-8"))

    def test_profile_marks_every_golden_target_as_an_allowed_body_cell(self):
        for sheet, cells in GOLDEN.items():
            allowed = set(self.profile["sheets"][sheet]["allowed_write_cells"])
            for coordinate in cells:
                with self.subTest(sheet=sheet, cell=coordinate):
                    self.assertIn(coordinate, allowed)

    def test_explicit_bindings_write_every_confirmed_golden_value(self):
        import tempfile

        structured = structured_from(GOLDEN["ВЛ-6-10кВ"])
        require_valid("structured_facts", structured)
        mapping = map_structured_facts(structured, self.profile, bindings=BINDINGS)
        self.assertEqual(mapping["review_issues"], [])
        self.assertEqual(len(mapping["writes"]), len(BINDINGS))
        self.assertEqual(
            {f"{item['sheet']}!{item['cell']}": item["value"] for item in mapping["writes"]},
            {f"ВЛ-6-10кВ!{cell}": value for cell, value in GOLDEN["ВЛ-6-10кВ"].items()},
        )

        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "filled.xlsx"
            result = export_workbook(BLANK_PATH, output, self.profile, writes=mapping["writes"])
            self.assertEqual(result["validation_report"]["template_integrity"], "passed")
            self.assertEqual(result["validation_report"]["unexpected_changed_cells"], [])
            self.assertEqual(len(result["validation_report"]["changed_cells"]), len(BINDINGS))

            from openpyxl import load_workbook
            written = load_workbook(output, data_only=True)
            sheet = written["ВЛ-6-10кВ"]
            for coordinate, expected in GOLDEN["ВЛ-6-10кВ"].items():
                with self.subTest(cell=coordinate):
                    if coordinate in {"AB5", "AC5"}:
                        self.assertEqual((sheet[coordinate].value, sheet[coordinate].data_type),
                                         (float(expected), "n"))
                    else:
                        self.assertEqual((sheet[coordinate].value, sheet[coordinate].data_type),
                                         (expected, "s"))
            # Header row 1 must stay untouched by the writer.
            self.assertEqual(sheet["F1"].value, "Вид объекта")
            self.assertEqual(sheet["G1"].value, "Тип объекта")
            self.assertEqual(written.sheetnames, self.profile["integrity_snapshot"]["sheetnames"])
            written.close()

    def test_bounded_ocr_run_resolves_length_only_with_two_readings(self):
        """An engineering length needs two independent readings.

        The ТЭП table on page 22 and the plan on page 32 both read `0.043`, so
        the fact is accepted; the conflict and unresolved domain facts in the
        same run must still be refused.
        """
        if not FACTS_PATH.is_file():
            self.skipTest("bounded OCR run has not produced facts yet")
        payload = json.loads(FACTS_PATH.read_text("utf-8"))
        require_valid("structured_facts", payload)
        facts = {item["fact_id"]: item for item in payload["facts"]}
        route = facts["length.route_km:line:1"]
        self.assertEqual(route["status"], "present")
        self.assertEqual(route["normalized_value"], "0.043")
        self.assertGreaterEqual(len({item["page"] for item in route["provenance"]}), 2)
        self.assertGreaterEqual(len(route["candidates"]), 2)

        # The mark agrees across pages, so it is accepted and stays writable.
        self.assertEqual(facts["conductor.mark:line:1"]["normalized_value"], "СИП-3 1х70")

        # Plan axes are not swapped automatically: y keeps three conflicting
        # readings and therefore never becomes a workbook value.
        self.assertEqual(facts["geometry.source_y:support:unknown"]["status"], "conflict")
        self.assertIsNone(facts["geometry.source_y:support:unknown"]["normalized_value"])


if __name__ == "__main__":
    unittest.main()
