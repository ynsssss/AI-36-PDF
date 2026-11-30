import unittest

from ai36_pdf.mapping import map_structured_facts
from ai36_pdf.validation import validate_payload


class MappingTests(unittest.TestCase):
    def test_selected_fact_becomes_a_write_with_provenance_trace(self):
        structured = {
            "schema_version": "1.0",
            "document": {"sha256": "a" * 64},
            "facts": [
                {
                    "fact_id": "fact-route",
                    "field_key": "length.route_km",
                    "entity_id": "line-1",
                    "status": "selected",
                    "raw_value": "43 м",
                    "normalized_value": "0.043",
                    "unit": "km",
                    "source_role": "working_schedule",
                    "provenance": [{"page": 22, "method": "ocr"}],
                }
            ],
            "derivations": [],
            "review_issues": [],
        }
        profile = {
            "sheets": {
                "ВЛ-6-10кВ": {
                    "allowed_write_cells": ["AB5"],
                    "header_paths": {"AB": "Линия / Протяженность по трассе, км"},
                }
            }
        }

        result = map_structured_facts(
            structured,
            profile,
            bindings=[
                {
                    "fact_id": "fact-route",
                    "entity_id": "line-1",
                    "sheet": "ВЛ-6-10кВ",
                    "cell": "AB5",
                    "row": 5,
                    "row_role": "line_parent",
                    "semantic_header_path": "Линия / Протяженность по трассе, км",
                }
            ],
        )

        self.assertEqual(result["writes"][0]["value"], "0.043")
        self.assertEqual(result["mapping_trace"][0]["provenance"], [{"page": 22, "method": "ocr"}])
        self.assertEqual(result["review_issues"], [])

    def test_fact_cannot_be_bound_to_another_entity(self):
        structured = {
            "document": {"sha256": "a" * 64},
            "facts": [{
                "fact_id": "support-108-name", "field_key": "support.name",
                "entity_id": "support:108", "status": "present",
                "normalized_value": "СВ-95", "provenance": [{"page": 24}],
            }],
            "review_issues": [],
        }
        profile = {"sheets": {"ВЛ-0,4кВ": {
            "allowed_write_cells": ["U6"],
            "header_paths": {"U": "Опора / Тип опоры"},
        }}}
        result = map_structured_facts(
            structured, profile,
            bindings=[{
                "fact_id": "support-108-name", "entity_id": "support:109",
                "sheet": "ВЛ-0,4кВ", "cell": "U6", "row": 6,
                "semantic_header_path": "Опора / Тип опоры",
            }],
        )
        self.assertEqual(result["writes"], [])
        self.assertIn("FACT_ENTITY_MISMATCH", {item["code"] for item in result["review_issues"]})

    def test_binding_semantics_must_match_the_registered_header(self):
        structured = {
            "document": {"sha256": "a" * 64},
            "facts": [{
                "fact_id": "fact-route", "field_key": "length.route_km",
                "entity_id": "line:1", "status": "present",
                "normalized_value": "0.043", "provenance": [{"page": 22}],
            }],
            "review_issues": [],
        }
        profile = {"sheets": {"ВЛ-6-10кВ": {
            "allowed_write_cells": ["P5"],
            "header_paths": {"P": "Характеристики объекта / Марка"},
        }}}
        result = map_structured_facts(
            structured, profile,
            bindings=[{
                "fact_id": "fact-route", "entity_id": "line:1",
                "sheet": "ВЛ-6-10кВ", "cell": "P5", "row": 5,
                "semantic_header_path": "Протяженность по трассе, км",
            }],
        )
        self.assertEqual(result["writes"], [])
        self.assertIn("TARGET_HEADER_MISMATCH", {item["code"] for item in result["review_issues"]})

    def test_equipment_type_is_not_written_as_a_product_mark(self):
        structured = {
            "document": {"sha256": "a" * 64},
            "facts": [{
                "fact_id": "equipment-type", "field_key": "equipment.type",
                "entity_id": "equipment:рлнд", "status": "present",
                "normalized_value": "РЛНД", "provenance": [{"page": 8}],
            }],
            "review_issues": [],
        }
        header = "Характеристики строящегося/реконструируемого объекта / Марка"
        profile = {"sheets": {"ВЛ-6-10кВ": {
            "allowed_write_cells": ["P6"], "header_paths": {"P": header},
        }}}
        result = map_structured_facts(
            structured, profile, bindings=[{
                "fact_id": "equipment-type", "entity_id": "equipment:рлнд",
                "sheet": "ВЛ-6-10кВ", "cell": "P6", "row": 6,
                "row_role": "equipment_parent", "semantic_header_path": header,
            }],
        )
        self.assertEqual(result["writes"], [])
        self.assertIn("FIELD_TARGET_POLICY_MISSING",
                      {item["code"] for item in result["review_issues"]})

    def test_present_geometry_requires_explicit_crs_and_xy_axis_order(self):
        structured = {
            "document": {"sha256": "a" * 64},
            "facts": [{
                "fact_id": "source-x", "field_key": "geometry.source_x",
                "entity_id": "support:108", "status": "present",
                "normalized_value": "335573.2794", "provenance": [{"page": 32}],
            }],
            "project_metadata": {
                "source_system": "AIS_KS",
                "source_record_id": "record-42",
                "object_id": "object-17",
                "pd_id": "pd-23",
                "source_document_sha256": "a" * 64,
                "source_metadata_sha256": "b" * 64,
                "coordinates": {"crs": None, "axis_order": None, "zone": None},
            },
            "applied_customer_decisions": [{
                "decision_id": "customer-answer-3", "answer_number": 3,
                "scope": {"applies_to": "all_projects"}, "applicable_pages": [],
                "rules": [{"rule_id": "coordinates.require-explicit-axis-order",
                           "outcome": "open", "statement": "explicit coordinate metadata required",
                           "field_key_prefixes": ["geometry."],
                           "release_condition": "valid_project_coordinate_metadata"}],
            }],
            "review_issues": [],
        }
        header = "Характеристики строящегося/реконструируемого объекта / Корордината x"
        profile = {"sheets": {"ВЛ-6-10кВ": {
            "allowed_write_cells": ["R29"], "header_paths": {"R": header},
        }}}
        binding = {
            "fact_id": "source-x", "entity_id": "support:108",
            "sheet": "ВЛ-6-10кВ", "cell": "R29", "row": 29,
            "row_role": "support", "semantic_header_path": header,
        }
        row_entities = {"ВЛ-6-10кВ": {"29": "support:108"}}
        result = map_structured_facts(
            structured, profile, bindings=[binding], row_entities=row_entities,
        )
        self.assertEqual(result["writes"], [])
        self.assertTrue({"GEOMETRY_CRS_NOT_CONFIRMED", "GEOMETRY_AXIS_ORDER_NOT_CONFIRMED"}
                        <= {item["code"] for item in result["review_issues"]})

        structured["project_metadata"]["coordinates"] = {"crs": "WGS-84", "axis_order": "XY", "zone": None}
        authorized = map_structured_facts(
            structured, profile, bindings=[binding], row_entities=row_entities,
        )
        self.assertEqual([item["value"] for item in authorized["writes"]], ["335573.2794"])
        coordinate_reference = authorized["mapping_trace"][0]["coordinate_reference"]
        self.assertEqual(coordinate_reference, {
            "crs": "WGS-84", "axis_order": "XY", "zone": None,
            "source_system": "AIS_KS", "source_record_id": "record-42",
            "object_id": "object-17", "pd_id": "pd-23",
            "source_document_sha256": "a" * 64,
            "source_metadata_sha256": "b" * 64,
        })
        self.assertEqual(validate_payload("mapping_trace", {
            "schema_version": "1.0.0", "entries": authorized["mapping_trace"],
        }), [])

        structured["project_metadata"]["source_document_sha256"] = "c" * 64
        mismatched = map_structured_facts(
            structured, profile, bindings=[binding], row_entities=row_entities,
        )
        self.assertEqual(mismatched["writes"], [])
        self.assertIn("GEOMETRY_METADATA_DOCUMENT_MISMATCH",
                      {item["code"] for item in mismatched["review_issues"]})
        structured["project_metadata"]["source_document_sha256"] = "a" * 64

        structured["project_metadata"]["coordinates"]["axis_order"] = "YX"
        swapped = map_structured_facts(
            structured, profile, bindings=[binding], row_entities=row_entities,
        )
        self.assertEqual(swapped["writes"], [])
        self.assertIn("GEOMETRY_AXIS_ORDER_NOT_CONFIRMED",
                      {item["code"] for item in swapped["review_issues"]})

    def test_commissioning_date_is_not_written_before_target_semantics_are_confirmed(self):
        structured = {
            "document": {"sha256": "a" * 64},
            "facts": [{
                "fact_id": "commissioning.date:project:17",
                "field_key": "commissioning.date", "entity_id": "project:17",
                "status": "present", "normalized_value": "2026-08-14",
                "provenance": [{"document_sha256": "a" * 64, "page": None,
                                "method": "metadata", "config": {"source_field": "oo.plan_comissioning_date"}}],
            }],
            "project_metadata": {
                "oo.plan_comissioning_date": "2026-08-14",
                "coordinates": {"crs": None, "axis_order": None},
            },
            "review_issues": [],
        }
        profile = {"sheets": {"ВЛ-6-10кВ": {
            "allowed_write_cells": ["B4"],
            "header_paths": {"B": "Наименование проекта"},
        }}}
        result = map_structured_facts(
            structured, profile,
            bindings=[{
                "fact_id": "commissioning.date:project:17", "entity_id": "project:17",
                "sheet": "ВЛ-6-10кВ", "cell": "B4", "row": 4,
                "semantic_header_path": "Наименование проекта",
            }],
        )
        self.assertEqual(result["writes"], [])
        self.assertIn("COMMISSIONING_DATE_TARGET_UNCONFIRMED",
                      {item["code"] for item in result["review_issues"]})

    def test_conflict_is_left_blank_and_reported(self):
        structured = {
            "schema_version": "1.0",
            "document": {"sha256": "a" * 64},
            "facts": [
                {
                    "fact_id": "fact-axis",
                    "field_key": "geometry.source_x",
                    "entity_id": "support-108",
                    "status": "conflict",
                    "raw_value": None,
                    "normalized_value": None,
                    "unit": None,
                    "source_role": "plan_callout",
                    "candidates": [
                        {"normalized_value": "335573.2794"},
                        {"normalized_value": "2203447.9965"},
                    ],
                    "provenance": [{"page": 32, "method": "ocr"}],
                }
            ],
            "derivations": [],
            "review_issues": [],
        }
        profile = {
            "sheets": {"ВЛ-6-10кВ": {"allowed_write_cells": ["R29"]}}
        }

        result = map_structured_facts(
            structured,
            profile,
            bindings=[
                {
                    "fact_id": "fact-axis",
                    "sheet": "ВЛ-6-10кВ",
                    "cell": "R29",
                    "row": 29,
                    "row_role": "support_parent",
                    "semantic_header_path": "Координата X",
                }
            ],
        )

        self.assertEqual(result["writes"], [])
        self.assertEqual(result["mapping_trace"], [])
        self.assertEqual(result["review_issues"][0]["code"], "FACT_NOT_WRITEABLE")

    def test_non_null_fact_without_provenance_is_not_writeable(self):
        structured = {
            "schema_version": "1.0",
            "document": {"sha256": "a" * 64},
            "facts": [
                {
                    "fact_id": "fact-name",
                    "field_key": "line.name",
                    "entity_id": "line-1",
                    "status": "selected",
                    "raw_value": "line",
                    "normalized_value": "line",
                    "unit": None,
                    "source_role": "working_plan",
                    "provenance": [],
                }
            ],
            "derivations": [],
            "review_issues": [],
        }
        profile = {"sheets": {"Sheet": {"allowed_write_cells": ["B3"]}}}

        result = map_structured_facts(
            structured,
            profile,
            bindings=[{"fact_id": "fact-name", "sheet": "Sheet", "cell": "B3"}],
        )

        self.assertEqual(result["writes"], [])
        self.assertEqual(result["review_issues"][0]["code"], "FACT_MISSING_PROVENANCE")


    def test_support_fact_requires_a_registered_row_entity(self):
        structured = {
            "document": {"sha256": "a" * 64},
            "entities": [{"entity_id": "support:108", "entity_type": "support"}],
            "facts": [{
                "fact_id": "support-type-108", "field_key": "support.type",
                "entity_id": "support:108", "status": "present",
                "normalized_value": "СВ-95", "provenance": [{"page": 24}],
            }],
            "review_issues": [],
        }
        profile = {"sheets": {"ВЛ-0,4кВ": {
            "allowed_write_cells": ["V29"],
            "header_paths": {"V": "Опора / Тип опоры"},
        }}}
        binding = {
            "fact_id": "support-type-108", "entity_id": "support:108",
            "sheet": "ВЛ-0,4кВ", "cell": "V29", "row": 29,
            "row_role": "support", "semantic_header_path": "Опора / Тип опоры",
        }
        unresolved = map_structured_facts(structured, profile, bindings=[binding])
        self.assertEqual(unresolved["writes"], [])
        self.assertIn("ROW_ENTITY_UNRESOLVED", {item["code"] for item in unresolved["review_issues"]})

        correct = map_structured_facts(
            structured, profile, bindings=[binding],
            row_entities={"ВЛ-0,4кВ": {"29": "support:108"}},
        )
        self.assertEqual([item["value"] for item in correct["writes"]], ["СВ-95"])
        self.assertEqual(correct["mapping_trace"][0]["row_entity_id"], "support:108")

        incorrect = map_structured_facts(
            structured, profile, bindings=[binding],
            row_entities={"ВЛ-0,4кВ": {"29": "support:109"}},
        )
        self.assertEqual(incorrect["writes"], [])
        self.assertIn("ROW_ENTITY_MISMATCH", {item["code"] for item in incorrect["review_issues"]})

    def test_grounding_fact_stays_review_until_p4_semantics_are_resolved(self):
        structured = {
            "document": {"sha256": "a" * 64},
            "facts": [{
                "fact_id": "grounding-section", "field_key": "grounding.downlead_cross_section",
                "entity_id": "support:108", "status": "derived", "normalized_value": "160",
                "unit": "mm2", "provenance": [{"page": 36}],
            }],
            "review_issues": [],
        }
        profile = {"sheets": {"ВЛ-6-10кВ": {
            "allowed_write_cells": ["Z29"],
            "header_paths": {"Z": "Сечение стального заземляющего проводника, мм2"},
        }}}
        result = map_structured_facts(
            structured, profile,
            bindings=[{
                "fact_id": "grounding-section", "entity_id": "support:108",
                "sheet": "ВЛ-6-10кВ", "cell": "Z29", "row": 29,
                "row_role": "support", "semantic_header_path": "Сечение стального заземляющего проводника, мм2",
            }],
            row_entities={"ВЛ-6-10кВ": {"29": "support:108"}},
        )
        self.assertEqual(result["writes"], [])
        self.assertIn("GROUNDING_RULE_UNRESOLVED", {item["code"] for item in result["review_issues"]})

    def test_unregistered_fact_key_cannot_use_an_arbitrary_matching_header(self):
        structured = {
            "document": {"sha256": "a" * 64},
            "facts": [{
                "fact_id": "custom", "field_key": "custom.unreviewed",
                "entity_id": "line:1", "status": "present", "normalized_value": "x",
                "provenance": [{"page": 1}],
            }],
            "review_issues": [],
        }
        profile = {"sheets": {"ВЛ-0,4кВ": {
            "allowed_write_cells": ["B4"], "header_paths": {"B": "Custom / Value"},
        }}}
        result = map_structured_facts(
            structured, profile,
            bindings=[{
                "fact_id": "custom", "entity_id": "line:1", "sheet": "ВЛ-0,4кВ",
                "cell": "B4", "row": 4, "semantic_header_path": "Custom / Value",
            }],
        )
        self.assertEqual(result["writes"], [])
        self.assertIn("FIELD_TARGET_POLICY_MISSING", {item["code"] for item in result["review_issues"]})

    def test_partial_project_title_and_supply_point_are_not_writeable(self):
        entity_id = "project:doc:1"
        fields = [
            ("title", "project.title", "2026/ПрЭС/26253/Т88"),
            ("supply", "project.supply_point", "ПС 35 Нижний Услон ВЛ 10 кВ №6"),
            ("voltage", "project.voltage_level_kv", "0.38"),
        ]
        structured = {
            "document": {"sha256": "a" * 64},
            "facts": [
                {"fact_id": fact_id, "field_key": field_key, "entity_id": entity_id,
                 "status": "present", "normalized_value": value,
                 "provenance": [{"page": 6, "method": "direct_text"}]}
                for fact_id, field_key, value in fields
            ],
            "review_issues": [],
        }
        profile = {"sheets": {"ВЛ-0,4кВ": {
            "allowed_write_cells": ["B4", "J4", "K4"],
            "header_paths": {
                "B": "Наименование проекта",
                "J": "Характеристики существующего объекта / Центр питания",
                "K": "Характеристики существующего объекта / Уровень напряжения, кВ",
            },
        }}}
        bindings = [
            {"fact_id": fact_id, "entity_id": entity_id, "field_key": field_key,
             "sheet": "ВЛ-0,4кВ", "cell": cell, "row": 4,
             "row_role": "project_header", "semantic_header_path": header}
            for (fact_id, field_key, _), cell, header in zip(
                fields,
                ("B4", "J4", "K4"),
                ("Наименование проекта",
                 "Характеристики существующего объекта / Центр питания",
                 "Характеристики существующего объекта / Уровень напряжения, кВ"),
            )
        ]

        result = map_structured_facts(structured, profile, bindings=bindings)

        self.assertEqual(
            [(write["field_key"], write["value"]) for write in result["writes"]],
            [("project.voltage_level_kv", "0.38")],
        )
        self.assertEqual(
            sum(issue["code"] == "FIELD_TARGET_POLICY_MISSING" for issue in result["review_issues"]),
            2,
        )

    def test_open_customer_decision_on_fact_evidence_page_blocks_export(self):
        # Use the actual project scope from the effective register, not a cached
        # rule artificially attached to an unrelated PDF hash.
        structured = {
            "document": {"sha256": "161c0310679bc018945aa070d5f794c8161ffca4011c341acea76dadcc808594"},
            "applied_customer_decisions": [{
                "decision_id": "customer-answer-8", "answer_number": 8,
                "applicable_pages": [27],
                "scope": {"kind": "project-pdf"},
                "rules": [{"rule_id": "havan.page27-support-allocation-open",
                           "outcome": "open", "statement": "no per-support allocation",
                           "field_key_prefixes": ["material.", "component."]}],
            }],
            "facts": [{
                "fact_id": "route-total", "field_key": "material.quantity",
                "entity_id": "line:1", "status": "present", "normalized_value": "0.016",
                "provenance": [{"page": 27}],
            }],
            "review_issues": [],
        }
        profile = {"sheets": {"ВЛ-0,4кВ": {
            "allowed_write_cells": ["AL4"],
            "header_paths": {"AL": "Материалы / Количество"},
        }}}
        result = map_structured_facts(
            structured, profile,
            bindings=[{
                "fact_id": "route-total", "entity_id": "line:1",
                "sheet": "ВЛ-0,4кВ", "cell": "AL4", "row": 4,
                "semantic_header_path": "Материалы / Количество",
            }],
        )
        self.assertEqual(result["writes"], [])
        self.assertIn("CUSTOMER_DECISION_OPEN_GATE",
                      {item["code"] for item in result["review_issues"]})

    def test_open_geometry_policy_does_not_block_unrelated_route_fact(self):
        structured = {
            "document": {"sha256": "a" * 64},
            "applied_customer_decisions": [{
                "decision_id": "customer-answer-3", "answer_number": 3,
                "scope": {"kind": "project-coordinate-policy", "applies_to": "all_projects"},
                "applicable_pages": [],
                "rules": [{"rule_id": "coordinates.require-explicit-axis-order",
                           "outcome": "open", "statement": "select a CRS",
                           "field_key_prefixes": ["geometry."]}],
            }],
            "facts": [{
                "fact_id": "route", "field_key": "length.route_km", "entity_id": "line:1",
                "status": "present", "normalized_value": "0.043",
                "provenance": [{"page": 22}],
            }],
            "review_issues": [],
        }
        profile = {"sheets": {"ВЛ-6-10кВ": {
            "allowed_write_cells": ["AB4"],
            "header_paths": {"AB": "Характеристики строящегося/реконструируемого объекта / Протяженность по трассе, км"},
        }}}
        result = map_structured_facts(
            structured, profile,
            bindings=[{
                "fact_id": "route", "entity_id": "line:1", "sheet": "ВЛ-6-10кВ",
                "cell": "AB4", "row": 4,
                "semantic_header_path": "Характеристики строящегося/реконструируемого объекта / Протяженность по трассе, км",
            }],
        )
        self.assertEqual([item["value"] for item in result["writes"]], ["0.043"])


if __name__ == "__main__":
    unittest.main()
