import json
import unittest
from pathlib import Path

from ai36_pdf.layouts import TEP_P22_LAYOUT
from ai36_pdf.tables import reconstruct_table

DOCUMENT_PATH = (
    Path(__file__).resolve().parents[1]
    / "artifacts/chulpanovo/extracted_document.p8_22_32.json"
)


def load_page22_blocks():
    if not DOCUMENT_PATH.is_file():
        raise unittest.SkipTest("committed bounded-run document is missing")
    payload = json.loads(DOCUMENT_PATH.read_text("utf-8"))
    page = next(item for item in payload["pages"] if item["page"] == 22)
    if page["ocr"]["status"] != "success":
        raise unittest.SkipTest("page 22 has no OCR evidence")
    return page["ocr"]["blocks"]


class RealTepTableTests(unittest.TestCase):
    def setUp(self):
        self.blocks = load_page22_blocks()
        self.result = reconstruct_table(self.blocks, TEP_P22_LAYOUT)

    def test_reconstruction_recovers_the_length_row_from_split_ocr_blocks(self):
        """The ТЭП length lives in three separate OCR blocks.

        A token regex cannot join a label, a unit and a value that live in
        different blocks, so the grid is what makes the reading visible.
        """
        row = self.result["logical_rows"][1]["values"]
        self.assertEqual(row["n"], "1")
        self.assertEqual(row["unit"], "м")
        self.assertEqual(row["value"], "43")
        self.assertIn("Протяженность", row["name"])
        self.assertIn("строительная длина", row["name"])

    def test_reconstruction_keeps_raw_blocks_for_audit(self):
        cells = {(cell["row"], cell["key"]): cell for cell in self.result["raw_cells"]}
        length_name = cells[(1, "name")]
        self.assertEqual(length_name["block_indices"], [19])
        self.assertEqual(length_name["raw_blocks"][0]["text"],
                         "Протяженность объекта (строительная длина ВЛ-10 кВ)")
        self.assertGreater(length_name["raw_blocks"][0]["score"], 0.9)

    def test_non_table_text_is_reported_as_unassigned_not_dropped(self):
        self.assertTrue(self.result["unassigned_blocks"], "page text must be retained")
        texts = {item["block"]["text"] for item in self.result["unassigned_blocks"]}
        self.assertIn("РАЗДЕЛ 2. Проект полосы отвода", texts)

    def test_result_is_always_review_required(self):
        self.assertEqual(self.result["status"], "review_required")


if __name__ == '__main__':
    unittest.main()
