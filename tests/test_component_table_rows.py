import unittest

from ai36_pdf.component_table_rows import infer_spatial_rows


class SpatialTableRowTests(unittest.TestCase):
    def test_groups_cells_below_explicit_table_headers(self):
        blocks = [
            {"text": "Позиция", "bbox_px": [0, 100, 60, 120]},
            {"text": "Наименование", "bbox_px": [90, 100, 190, 120]},
            {"text": "Ед. изм.", "bbox_px": [240, 100, 290, 120]},
            {"text": "Кол-во", "bbox_px": [300, 100, 360, 120]},
            {"text": "1", "bbox_px": [10, 140, 20, 160]},
            {"text": "Круг Ф16, ГОСТ 2590-86", "bbox_px": [90, 140, 220, 160]},
            {"text": "м", "bbox_px": [250, 140, 270, 160]},
            {"text": "3", "bbox_px": [320, 140, 330, 160]},
            {"text": "2", "bbox_px": [10, 185, 20, 205]},
            {"text": "Круг Ф8, ГОСТ 2590-86", "bbox_px": [90, 185, 220, 205]},
            {"text": "м", "bbox_px": [250, 185, 270, 205]},
            {"text": "7.5", "bbox_px": [320, 185, 345, 205]},
        ]

        rows = infer_spatial_rows(blocks)

        self.assertEqual(len(rows), 2)
        self.assertIn("Круг Ф16", rows[0]["raw_text"])
        self.assertIn("3", rows[0]["raw_text"])
        self.assertIn("Круг Ф8", rows[1]["raw_text"])
        self.assertEqual(rows[0]["block_indices"], [4, 5, 6, 7])
        self.assertEqual(rows[0]["raw_blocks"][0]["bbox_px"], [10, 140, 20, 160])

    def test_requires_multiple_table_header_categories(self):
        blocks = [
            {"text": "Наименование", "bbox_px": [10, 20, 100, 40]},
            {"text": "Заземление опор", "bbox_px": [10, 80, 100, 100]},
        ]
        self.assertEqual(infer_spatial_rows(blocks), [])

    def test_large_vertical_gap_ends_candidate_table(self):
        blocks = [
            {"text": "Позиция", "bbox_px": [0, 100, 60, 120]},
            {"text": "Наименование", "bbox_px": [90, 100, 190, 120]},
            {"text": "Ед. изм.", "bbox_px": [240, 100, 290, 120]},
            {"text": "Кол-во", "bbox_px": [300, 100, 360, 120]},
            {"text": "1", "bbox_px": [10, 140, 20, 160]},
            {"text": "Круг Ф16", "bbox_px": [90, 140, 160, 160]},
            {"text": "м", "bbox_px": [250, 140, 270, 160]},
            {"text": "3", "bbox_px": [320, 140, 330, 160]},
            {"text": "Техническое примечание вне таблицы",
             "bbox_px": [90, 500, 250, 520]},
        ]

        rows = infer_spatial_rows(blocks)

        self.assertEqual(len(rows), 1)
        self.assertNotIn("Техническое примечание", rows[0]["raw_text"])


if __name__ == "__main__":
    unittest.main()