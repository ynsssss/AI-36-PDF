"""Evidence-preserving extraction of assignment and ТЭХ header facts."""

import unittest

from ai36_pdf.header_facts import extract_header_fact_groups


DOC_HASH = "a" * 64


def extracted(assignment_voltage="10"):
    return {
        "document": {"path": "plan.pdf", "sha256": DOC_HASH, "page_count": 24},
        "pages": [
            {
                "page": 6,
                "native_text": {
                    "status": "usable",
                    "text": (
                        "Задание на проектирование\nДоговор ТП №2026/ПрЭС/26253/Т88\n"
                        f"уровень напряжения {assignment_voltage} кВ\n"
                        "ПС 35 Нижний Услон"
                    ),
                },
            },
            {
                "page": 24,
                "ocr": {
                    "status": "success", "engine": "PaddleOCR", "config": {"limit": 640},
                    "blocks": [
                        {"text": "Центр питания", "bbox_px": [100, 100, 220, 120], "score": 0.94},
                        {"text": "ПС 35 Нижний Услон", "bbox_px": [500, 101, 680, 121], "score": 0.93},
                        {"text": "Уробень напряжения кВ", "bbox_px": [100, 150, 250, 170], "score": 0.97},
                        {"text": "10 kB", "bbox_px": [500, 151, 560, 171], "score": 0.83},
                    ],
                },
            },
        ],
    }


class HeaderFactsTests(unittest.TestCase):
    def test_assignment_and_tep_readings_join_one_fact_with_full_provenance(self):
        groups = {g.field_key: g for g in extract_header_fact_groups(extracted())}

        title = groups["project.title"]
        self.assertEqual(title.entity_hint, f"project:doc:{DOC_HASH}")
        self.assertEqual(title.resolution_status, "selected")
        self.assertEqual(title.candidates[0].normalized_value, "2026/ПрЭС/26253/Т88")
        self.assertEqual(title.candidates[0].provenance[0].document_sha256, DOC_HASH)
        self.assertEqual(title.candidates[0].provenance[0].page, 6)

        supply = groups["project.supply_point"]
        self.assertEqual(supply.resolution_status, "selected")
        self.assertEqual(len(supply.candidates), 2)
        tep_evidence = next(c for c in supply.candidates if c.source_role == "working_schedule")
        self.assertEqual(tep_evidence.provenance[0].bbox_px, (500.0, 101.0, 680.0, 121.0))
        self.assertEqual(tep_evidence.provenance[0].config["label_bbox_px"], [100, 100, 220, 120])

        voltage = groups["project.voltage_level_kv"]
        self.assertEqual(voltage.resolution_status, "selected")
        self.assertEqual(voltage.candidates[0].normalized_value, "10")

    def test_conflicting_assignment_and_tep_voltage_stays_review_required(self):
        groups = {g.field_key: g for g in extract_header_fact_groups(extracted("0.38"))}
        voltage = groups["project.voltage_level_kv"]
        self.assertEqual(voltage.resolution_status, "review_required")
        self.assertIsNone(voltage.selected_candidate_index)
        self.assertEqual({c.normalized_value for c in voltage.candidates}, {"0.38", "10"})

    def test_unrelated_native_page_does_not_become_assignment(self):
        document = extracted("0.38")
        document["pages"] = [
            {"page": 1, "native_text": {"status": "usable", "text": "Уровень напряжения 10 кВ"}},
            {"page": 6, "native_text": {"status": "usable", "text":
                "Задание на проектирование\nУровень напряжения 0.38 кВ"}},
        ]
        voltage = next(g for g in extract_header_fact_groups(document)
                       if g.field_key == "project.voltage_level_kv")
        self.assertEqual(len(voltage.candidates), 2)
        self.assertEqual(voltage.resolution_status, "selected")
        assert voltage.selected_candidate_index is not None
        winner = voltage.candidates[voltage.selected_candidate_index]
        self.assertEqual(winner.normalized_value, "0.38")
        self.assertEqual(winner.provenance[0].page, 6)
        self.assertEqual([c.source_role for c in voltage.candidates], ["document_text", "assignment"])

    def test_native_assignment_disagreement_is_not_discarded(self):
        for readings in (
            [(6, "10"), (7, "0.38")],
            [(6, "10"), (6, "0.38")],
        ):
            with self.subTest(readings=readings):
                texts = {}
                for page, value in readings:
                    texts.setdefault(page, "Задание на проектирование\n")
                    texts[page] += f"Уровень напряжения {value} кВ\n"
                document = {"document": {"sha256": DOC_HASH}, "pages": [
                    {"page": page, "native_text": {"status": "usable", "text": text}}
                    for page, text in texts.items()
                ]}
                voltage = next(g for g in extract_header_fact_groups(document)
                               if g.field_key == "project.voltage_level_kv")
                self.assertEqual(voltage.resolution_status, "conflict")
                self.assertIsNone(voltage.selected_candidate_index)
                self.assertEqual({c.normalized_value for c in voltage.candidates}, {"10", "0.38"})

    def test_native_value_without_assignment_context_is_review_only(self):
        document = {"document": {"sha256": DOC_HASH}, "pages": [
            {"page": 1, "native_text": {"status": "usable", "text": "Уровень напряжения 10 кВ"}},
        ]}
        voltage = extract_header_fact_groups(document)[0]
        self.assertEqual(voltage.resolution_status, "review_required")
        self.assertEqual(voltage.candidates[0].source_role, "document_text")


if __name__ == "__main__":
    unittest.main()
