"""Header evidence produces candidate paths; the shared mapper approves writes.

The target sheet names its columns, so a candidate can be derived from the
semantic header path. This does not by itself make the field value writeable.
"""

import json
import unittest
from pathlib import Path

from ai36_pdf.header_mapping import build_header_bindings, build_structured_header_bindings
from ai36_pdf.project_header import extract_project_header

PROFILE = json.loads(
    (Path(__file__).resolve().parents[1]
     / "artifacts/templates/canonical_template_profile.v5.json").read_text("utf-8"))

# Native text from ПРД Хаванский А. О Т88-06.pdf pages 6 and 7.
PAGES = [
    {"page": 6, "text": """ЗАДАНИЕ
НА ПРОЕКТИРОВАНИЕ ОБЪЕКТА
(ДО 35 КВ)
Строительство ВЛ 0,4кВ КТП -601
Договор ТП №2026/ПрЭС/26253/Т88, заявитель – Хаванский Антон
Олегович
Вид работ:
Капитальное строительство
Максимальная мощность 15.0 кВт, уровень напряжения 0.38 кВ;
ПС 35 Нижний Услон ВЛ 10 кВ №6 Нижний Услон-Завод к проектируемой опоре ВЛ 0.4
кВ Л.2 КТП- 601
""", "method": "direct_text", "engine": "PyMuPDF"},
    {"page": 7, "text": """ВЛ-0,4кВ Л.2
КТП-601
Заявленная мощность: 15,0 кВт. Уровень напряжения: 0,38 кВ. Категория надежности электроснабжения: III.
""", "method": "direct_text", "engine": "PyMuPDF"},
]

# field key -> the semantic header path it must land under.
EXPECTED_PATHS = {
    "project.title": "Наименование проекта",
    "project.voltage_level_kv": "Характеристики существующего объекта / Уровень напряжения, кВ",
    "project.supply_point": "Характеристики существующего объекта / Центр питания",
}


class HeaderBindingTests(unittest.TestCase):
    def setUp(self):
        self.header = extract_project_header(PAGES)

    def test_bindings_are_derived_from_the_header_paths(self):
        bindings = build_header_bindings(self.header, sheet="ВЛ-0,4кВ", row=4)
        self.assertTrue(bindings, "the header must produce bindings")
        for binding in bindings:
            self.assertEqual(binding["sheet"], "ВЛ-0,4кВ")
            self.assertEqual(binding["row"], 4)

    def test_each_field_lands_under_its_own_header(self):
        bindings = build_header_bindings(self.header, sheet="ВЛ-0,4кВ", row=4)
        by_fact = {b["field_key"]: b for b in bindings}
        for key, expected_path in EXPECTED_PATHS.items():
            with self.subTest(key=key):
                self.assertIn(key, by_fact)
                self.assertEqual(by_fact[key]["semantic_header_path"], expected_path)

    def test_target_cells_are_inside_the_allowed_body_region(self):
        bindings = build_header_bindings(self.header, sheet="ВЛ-0,4кВ", row=4)
        allowed = set(PROFILE["sheets"]["ВЛ-0,4кВ"]["allowed_write_cells"])
        for binding in bindings:
            with self.subTest(cell=binding["cell"]):
                self.assertIn(binding["cell"], allowed,
                              f"{binding['cell']} is not a writable body cell")

    def test_voltage_goes_to_the_kv_column_of_the_header_row(self):
        bindings = build_header_bindings(self.header, sheet="ВЛ-0,4кВ", row=4)
        voltage = next(b for b in bindings if b["field_key"] == "project.voltage_level_kv")
        # K is 'Уровень напряжения, кВ' on this sheet.
        self.assertEqual(voltage["cell"], "K4")

    def test_duplicate_header_matches_are_not_silently_resolved_to_first_column(self):
        path = EXPECTED_PATHS["project.voltage_level_kv"]
        profile = {"sheets": {"ВЛ-0,4кВ": {
            "header_paths": {"K": path, "AA": path},
            "allowed_write_cells": ["K4", "AA4"],
        }}}
        bindings = build_header_bindings(
            self.header, sheet="ВЛ-0,4кВ", row=4, profile=profile,
        )
        self.assertNotIn(
            "project.voltage_level_kv",
            {binding["field_key"] for binding in bindings},
        )

    def test_a_field_with_no_matching_column_produces_no_binding(self):
        """work_kind has no column; it must be dropped, not written somewhere."""
        bindings = build_header_bindings(self.header, sheet="ВЛ-0,4кВ", row=4)
        self.assertNotIn("project.work_kind", {b["field_key"] for b in bindings})

    def test_unknown_sheet_yields_no_bindings_rather_than_a_guess(self):
        bindings = build_header_bindings(self.header, sheet="НетТакого", row=4)
        self.assertEqual(bindings, [])

    def test_structured_header_bindings_carry_exact_fact_entity_and_header(self):
        entity_id = "project:doc:" + "a" * 64
        facts = [
            {"fact_id": f"{field_key}:{entity_id}", "field_key": field_key,
             "entity_id": entity_id, "status": "present", "normalized_value": "value"}
            for field_key in EXPECTED_PATHS
        ]
        bindings = build_structured_header_bindings(
            facts, project_entity_id=entity_id, sheet="ВЛ-0,4кВ", row=4,
            profile=PROFILE,
        )
        by_fact = {binding["field_key"]: binding for binding in bindings}
        self.assertEqual(set(by_fact), set(EXPECTED_PATHS))
        for field_key, binding in by_fact.items():
            self.assertEqual(binding["fact_id"], f"{field_key}:{entity_id}")
            self.assertEqual(binding["entity_id"], entity_id)
            self.assertEqual(binding["semantic_header_path"], EXPECTED_PATHS[field_key])
            self.assertIn(binding["cell"], PROFILE["sheets"]["ВЛ-0,4кВ"]["allowed_write_cells"])

    def test_structured_header_bindings_ignore_other_projects_and_unsupported_fields(self):
        facts = [
            {"fact_id": "wrong-project", "field_key": "project.title",
             "entity_id": "project:other", "status": "present", "normalized_value": "x"},
            {"fact_id": "no-column", "field_key": "project.work_kind",
             "entity_id": "project:doc:" + "a" * 64, "status": "present", "normalized_value": "x"},
        ]
        bindings = build_structured_header_bindings(
            facts, project_entity_id="project:doc:" + "a" * 64,
            sheet="ВЛ-0,4кВ", row=4, profile=PROFILE,
        )
        self.assertEqual(bindings, [])


if __name__ == '__main__':
    unittest.main()