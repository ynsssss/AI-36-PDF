import unittest

from ai36_pdf.candidates import extract_candidate_groups, extract_table_candidate_groups
from ai36_pdf.contracts import Provenance
from ai36_pdf.tables import reconstruct_table


PROVENANCE = Provenance(
    document_sha256="a" * 64, page=22, bbox_px=(194, 861, 1127, 888),
    method="ocr", engine="PaddleOCR", config={}, render_dpi=150,
)

TEP_TABLE = {
    "table_id": "chulp_p22_tep_indicators",
    "status": "review_required",
    "raw_cells": [],
    "logical_rows": [
        {"row": 1, "values": {
            "n": "1",
            "name": "Протяженность объекта (строительная длина ВЛ-10 кВ)",
            "unit": "м", "value": "43"}},
        {"row": 2, "values": {
            "n": "2", "name": "Ширина защитной (охранной) зоны ВЛ-10 кВ",
            "unit": "м", "value": "10"}},
    ],
    "unassigned_blocks": [],
    "issues": [],
}

BORDER_TABLE = {
    "table_id": "land_take",
    "status": "review_required",
    "raw_cells": [],
    "logical_rows": [
        {"row": 3, "values": {
            "n": "3", "name": "Площадь землеотвода (охранной зоны)",
            "unit": "M2", "value": "430"}},
    ],
    "unassigned_blocks": [],
    "issues": [],
}


def group_of(groups, field_key, entity_hint="line:1"):
    matches = [g for g in groups
               if g.field_key == field_key and g.entity_hint == entity_hint]
    return matches[0] if matches else None


class TableCandidateTests(unittest.TestCase):
    def _groups(self, tables, page_number=22):
        page = {
            "page": page_number,
            "size_pt": [595, 842],
            "rotation": 0,
            "native_text": {"status": "empty", "text": "", "blocks": []},
            "render": {"dpi": 150, "path": None},
            "ocr": {"status": "error", "engine": None, "config": {}, "blocks": []},
            "tables": tables,
        }
        return extract_table_candidate_groups(
            {"document": {"sha256": "a" * 64}, "pages": [page]},
            provenance_for=lambda index: PROVENANCE,
        )

    def test_label_unit_and_value_from_one_row_become_a_length_candidate(self):
        groups = self._groups([TEP_TABLE])
        group = group_of(groups, "length.route_km")
        self.assertIsNotNone(group)
        candidate = group.candidates[0]
        self.assertEqual(candidate.normalized_value, "0.043")
        self.assertEqual(candidate.unit, "km")
        self.assertEqual(candidate.source_role, "working_schedule")
        self.assertIn("43", candidate.raw_value)

    def test_row_without_length_label_is_not_invented(self):
        groups = self._groups([TEP_TABLE])
        fields = {g.field_key for g in groups}
        self.assertNotIn("length.route_km", fields - {"length.route_km"})
        # The second row (охранная зона, 10 м) must not become a route length.
        values = [c.normalized_value for g in groups if g.field_key == "length.route_km"
                  for c in g.candidates]
        self.assertEqual(values, ["0.043"])

    def test_unitless_or_unrelated_quantity_stays_out_of_lengths(self):
        groups = self._groups([BORDER_TABLE])
        self.assertEqual([g for g in groups if g.field_key.startswith("length.")], [])

    def test_reconstructed_table_is_review_only_until_cross_checked(self):
        """A single table row must not confirm a length on its own."""
        groups = self._groups([TEP_TABLE])
        group = group_of(groups, "length.route_km")
        self.assertEqual(group.resolution_status, "review_required")
        self.assertIsNone(group.selected_candidate_index)

    def test_table_candidate_keeps_each_contributing_cell_bbox(self):
        blocks = [
            {"text": "Протяженность объекта ВЛ-10 кВ", "bbox_px": [0, 0, 60, 20], "score": 0.9},
            {"text": "м", "bbox_px": [60, 0, 70, 20], "score": 0.91},
            {"text": "43", "bbox_px": [70, 0, 90, 20], "score": 0.92},
        ]
        table = reconstruct_table(
            blocks,
            {
                "table_id": "tep-grid",
                "x_edges": [0, 60, 70, 100],
                "y_edges": [0, 30],
                "columns": [
                    {"key": "name", "type": "text"},
                    {"key": "unit", "type": "unit"},
                    {"key": "value", "type": "decimal"},
                ],
            },
        )
        page_provenance = Provenance(
            document_sha256="a" * 64, page=22, bbox_px=None,
            method="ocr", engine="PaddleOCR", config={"limit": 640}, render_dpi=150,
        )

        groups = extract_table_candidate_groups(
            {"document": {"sha256": "a" * 64},
             "pages": [{"page": 22, "tables": [table]}]},
            provenance_for=lambda _page: page_provenance,
        )

        candidate = next(group for group in groups if group.field_key == "length.route_km").candidates[0]
        evidence = candidate.provenance
        self.assertEqual(
            {tuple(item.bbox_px) for item in evidence if item.bbox_px is not None},
            {(0.0, 0.0, 60.0, 20.0), (60.0, 0.0, 70.0, 20.0),
             (70.0, 0.0, 90.0, 20.0)},
        )
        self.assertEqual({item.config["table_id"] for item in evidence}, {"tep-grid"})
        self.assertEqual({item.config["table_row"] for item in evidence}, {0})
        self.assertEqual({item.config["table_cell"] for item in evidence}, {"name", "unit", "value"})
        self.assertEqual(
            {item.config["raw_block_text"] for item in evidence},
            {"Протяженность объекта ВЛ-10 кВ", "м", "43"},
        )

    def test_tables_do_not_displace_free_text_candidates(self):
        page = {
            "page": 32,
            "native_text": {"status": "empty", "text": "", "blocks": []},
            "render": {"dpi": 150, "path": None},
            "ocr": {"status": "success", "engine": "PaddleOCR", "config": {},
                    "blocks": [{"text": "СИП-3 3x(1x70), L=0.043 км",
                                "bbox_px": [10, 20, 240, 45], "score": 0.91}]},
            "tables": [],
        }
        document = {"document": {"sha256": "a" * 64}, "pages": [page]}
        combined = extract_candidate_groups(document) + self._groups([TEP_TABLE], page_number=22)
        route_groups = [g for g in combined if g.field_key == "length.route_km"]
        self.assertTrue(route_groups)
        pages = {p.page for g in route_groups for c in g.candidates
                 for p in c.provenance}
        self.assertEqual(pages, {22, 32})


if __name__ == '__main__':
    unittest.main()
