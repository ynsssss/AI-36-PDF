import unittest

from ai36_pdf.candidates import extract_candidate_groups


class CandidateExtractionTests(unittest.TestCase):
    def _text_document(self, text):
        return {'document': {'sha256': 'a' * 64, 'page_count': 1},
                'pages': [{'page': 1, 'native_text': {'status': 'usable', 'text': text},
                           'render': {}, 'ocr': {}, 'tables': []}]}

    def test_explicit_length_is_not_reparsed_as_truncated_unitless_number(self):
        groups = extract_candidate_groups(self._text_document('Строительная длина = 43 м'))
        route = next(g for g in groups if g.field_key == 'length.route_km')
        self.assertEqual([c.normalized_value for c in route.candidates], ['0.043'])

    def test_demolition_and_clearance_do_not_become_route_length(self):
        groups = extract_candidate_groups(self._text_document('Демонтаж L=0.025 км. Габарит 6 м.'))
        routes = [g for g in groups if g.field_key == 'length.route_km']
        self.assertFalse(any(g.candidates for g in routes))

    def test_unitless_length_requires_explicit_unit_evidence(self):
        groups = extract_candidate_groups(self._text_document('Протяженность объекта (строительная длина ВЛ-10 кВ) = 43'))
        routes = [g for g in groups if g.field_key == 'length.route_km']
        self.assertFalse(any(g.resolution_status == 'selected' for g in routes))

    def test_extracts_engineering_candidates_and_keeps_assignment_length_separate(self):
        extracted = {
            "schema_version": "1.0",
            "document": {"path": "plan.pdf", "sha256": "a" * 64, "page_count": 1},
            "pages": [
                {
                    "page": 1,
                    "render": {"dpi": 150, "path": "page.png"},
                    "native_text": {
                        "status": "usable",
                        "text": (
                            "Задание: ориентировочная протяженность 0,030 км. "
                            "План: СИП-3 3x(1x70), L=0.043 км, опора №108, "
                            "x=335573.2794 y=2203447.9965"
                        ),
                        "blocks": [
                            {
                                "text": (
                                    "Задание: ориентировочная протяженность 0,030 км. "
                                    "План: СИП-3 3x(1x70), L=0.043 км, опора №108, "
                                    "x=335573.2794 y=2203447.9965"
                                ),
                                "bbox_pt": [0, 0, 400, 300],
                                "block_type": 0,
                            }
                        ],
                    },
                    "ocr": {"status": "not_needed", "blocks": []},
                    "tables": [],
                }
            ],
            "fact_groups": [],
            "review_issues": [],
        }

        groups = extract_candidate_groups(extracted)
        by_key = {group.field_key: group for group in groups}

        self.assertEqual(by_key["length.assignment_km"].candidates[0].normalized_value, "0.030")
        self.assertEqual(by_key["length.route_km"].candidates[0].normalized_value, "0.043")
        self.assertEqual(by_key["conductor.mark"].candidates[0].normalized_value, "СИП-3 1х70")
        self.assertEqual(
            by_key["conductor.phase_conductor_count"].candidates[0].normalized_value,
            3,
        )
        self.assertEqual(by_key["support.local_id"].candidates[0].normalized_value, "108")
        self.assertEqual(
            by_key["geometry.source_x"].candidates[0].normalized_value,
            "335573.2794",
        )
        self.assertEqual(by_key["length.route_km"].candidates[0].provenance[0].page, 1)

    def test_ocr_blocks_are_used_when_native_text_is_not_usable(self):
        extracted = {
            "schema_version": "1.0",
            "document": {"path": "scan.pdf", "sha256": "b" * 64, "page_count": 1},
            "pages": [
                {
                    "page": 1,
                    "render": {"dpi": 300, "path": "page.png"},
                    "native_text": {"status": "empty", "text": "", "blocks": []},
                    "ocr": {
                        "status": "success",
                        "engine": "FakeOCR",
                        "config": {"limit": 640},
                        "blocks": [
                            {
                                "text": "Реклоузер 10 кВ, РЛНД",
                                "bbox_px": [1, 2, 100, 30],
                                "score": 0.88,
                            }
                        ],
                    },
                    "tables": [],
                }
            ],
            "fact_groups": [],
            "review_issues": [],
        }

        groups = extract_candidate_groups(extracted)
        equipment = {c.normalized_value for g in groups if g.field_key == "equipment.type" for c in g.candidates}

        self.assertEqual(equipment, {"реклоузер", "РЛНД"})
        self.assertTrue(all(c.provenance[0].bbox_px == (1, 2, 100, 30) for g in groups for c in g.candidates))
        self.assertTrue(all(c.ocr_confidence == 0.88 for g in groups for c in g.candidates))


if __name__ == "__main__":
    unittest.main()
