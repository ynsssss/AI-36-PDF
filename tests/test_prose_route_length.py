"""Prose route length: 'длиной 0.040 км' must be recognised as route_km.

Real Havan page 13 states the line length in prose: 'проводом СИП-4 4х16
длиной 0.040 км'. Only the plan callout (page 29, 'L=40м') was recognised
before, which left the route length resting on a single source and therefore
review_required. The prose reading is a lower-priority source: it must never
outrank a plan or a ТЭП table, but it does confirm them.
"""

import unittest

from ai36_pdf.candidates import merge_candidate_groups


def _document_with_blocks(blocks_by_page):
    pages = []
    for number, blocks in blocks_by_page.items():
        pages.append({
            "page": number,
            "native_text": {"status": "empty", "text": "", "blocks": []},
            "ocr": {
                "status": "success",
                "engine": "FakeOCR",
                "config": {},
                "blocks": [
                    {"text": text, "bbox_px": [10, 10 + 30 * i, 400, 30 + 30 * i],
                     "score": 0.95}
                    for i, text in enumerate(blocks)
                ],
            },
        })
    return {"document": {"path": "s.pdf", "sha256": "a" * 64,
                         "page_count": len(pages)},
            "pages": pages, "fact_groups": [], "review_issues": [],
            "schema_version": "1.0"}


def _group(document, field_key):
    groups = [group for group in merge_candidate_groups(document)
              if group.field_key == field_key]
    return groups[0] if groups else None


PROSE_PAGE = {
    1: [
        "Строительство отпаечной ВЛ 0,4 кВ Л.2 КТП -601 от сущ. оп.№-78",
        "проводом СИП-4 4х16",
        "длиной 0.040 км по вновь устанавливаемым железобетонным опорам",
    ],
}


class ProseRouteLengthTests(unittest.TestCase):
    def test_prose_length_is_recognised_as_route_length(self):
        group = _group(_document_with_blocks(PROSE_PAGE), "length.route_km")
        self.assertIsNotNone(group, "the prose reading must produce a group")
        self.assertEqual(len(group.candidates), 1)
        # Decimal keeps the significant zero the OCR text carried.
        self.assertEqual(group.candidates[0].normalized_value, "0.040")

    def test_prose_length_is_ranked_below_a_plan_callout(self):
        """The plan outranks prose, so a matching pair resolves to 'selected'."""
        document = _document_with_blocks({
            1: PROSE_PAGE[1],
            2: ["Провод СИП-4 4х16 L=40м ВЛ 0,4 кВ Л.2 план трассы"],
        })
        group = _group(document, "length.route_km")
        self.assertEqual(len(group.candidates), 2,
                         "both readings must be kept as candidates")
        self.assertEqual(group.resolution_status, "selected")
        self.assertIsNotNone(group.selected_candidate_index)
        winner = group.candidates[group.selected_candidate_index]
        self.assertEqual(winner.source_role, "working_plan")

    def test_prose_length_alone_is_not_yet_confirmed(self):
        """One prose reading is a single source: it stays review_required."""
        group = _group(_document_with_blocks(PROSE_PAGE), "length.route_km")
        self.assertEqual(group.resolution_status, "review_required")

    def test_prose_length_does_not_become_a_wire_length(self):
        """'проводом СИП-4 ... длиной' is the line length, not the wire length."""
        document = _document_with_blocks(PROSE_PAGE)
        group = _group(document, "length.wire_km")
        self.assertTrue(group is None or not group.candidates,
                        "prose line length must not be recorded as a wire length")

    def test_non_length_prose_is_still_rejected(self):
        """The existing negative filter must keep holding for prose reads."""
        document = _document_with_blocks({
            1: ["Расстояние между опорами (длина пролета ВЛ-0,4) 40 м",
                "Габарит опоры 12 м"],
        })
        group = _group(document, "length.route_km")
        self.assertTrue(group is None or not group.candidates,
                        "span and clearance prose must not become a route length")


if __name__ == '__main__':
    unittest.main()