from decimal import Decimal
import unittest

from ai36_pdf.contracts import Candidate, FactGroup, Provenance
from ai36_pdf.structured_facts import build_structured_facts
from ai36_pdf.validation import require_valid


PROVENANCE = Provenance(
    document_sha256="a" * 64,
    page=32,
    bbox_px=(1, 2, 3, 4),
    method="ocr",
    engine="PaddleOCR",
    config={"limit": 640},
    render_dpi=150,
)


def candidate(raw, normalized, field_type, role="working_plan", unit=None):
    return Candidate(
        raw_value=raw,
        normalized_value=normalized,
        unit=unit,
        semantic_type=field_type,
        source_role=role,
        provenance=(PROVENANCE,),
        ocr_confidence=0.9,
        context_confidence=0.8,
    )


class StructuredFactsTests(unittest.TestCase):
    def test_selected_group_becomes_a_fact_without_losing_raw_value(self):
        group = FactGroup(
            field_key="length.route_km",
            entity_hint="line:1",
            candidates=(candidate("43 м", "0.043", "route_length", unit="km"),),
            resolution_status="selected",
            rule_id="source_precedence.v1",
            selected_candidate_index=0,
        )
        extracted = {
            "document": {"path": "plan.pdf", "sha256": "a" * 64, "page_count": 1},
            "review_issues": [],
        }

        result = build_structured_facts(extracted, [group])

        fact = result["facts"][0]
        self.assertEqual(fact["status"], "present")
        self.assertEqual(fact["raw_value"], "43 м")
        self.assertEqual(fact["normalized_value"], "0.043")
        self.assertEqual(fact["provenance"][0]["document_sha256"], "a" * 64)

    def test_ais_date_is_preserved_as_unresolved_metadata_evidence_without_a_page(self):
        extracted = {
            "document": {"path": "plan.pdf", "sha256": "a" * 64, "page_count": 1},
            "review_issues": [],
        }
        metadata = {
            "schema_version": "1.0.0", "source_system": "AIS_KS",
            "source_record_id": "record-42", "retrieved_at": "2026-10-07T12:00:00+03:00",
            "source_document_sha256": "a" * 64, "source_metadata_sha256": "b" * 64,
            "object_id": "object-17", "object_code": "OBJ-17", "pd_id": "pd-23",
            "pd_number": "ПД-23", "pd_name": "Проект линии", "file_ids": ["file-1"],
            "coordinates": {"crs": None, "axis_order": None, "zone": None},
            "oo.plan_comissioning_date": "2026-08-14",
        }

        result = build_structured_facts(extracted, [], project_metadata=metadata)
        require_valid("structured_facts", result)

        fact = next(item for item in result["facts"] if item["field_key"] == "commissioning.date")
        self.assertEqual(fact["status"], "unresolved")
        self.assertIsNone(fact["normalized_value"])
        self.assertEqual(fact["candidates"][0]["raw_value"], "2026-08-14")
        provenance = fact["provenance"][0]
        self.assertIsNone(provenance["page"])
        self.assertEqual(provenance["config"]["source_field"], "oo.plan_comissioning_date")
        self.assertEqual(provenance["config"]["source_metadata_sha256"], "b" * 64)
        self.assertEqual(result["project_metadata"]["oo.plan_comissioning_date"], "2026-08-14")

    def test_explicit_null_ais_date_emits_a_not_found_fact_without_pdf_fallback(self):
        extracted = {
            "document": {"path": "plan.pdf", "sha256": "a" * 64, "page_count": 1},
            "review_issues": [],
            "pages": [{"page": 1, "native_text": {"status": "usable", "text": "Ввод в эксплуатацию 2021-05-06"}}],
        }
        metadata = {
            "schema_version": "1.0.0", "source_system": "AIS_KS",
            "source_record_id": "record-42", "retrieved_at": "2026-10-07T12:00:00+03:00",
            "source_document_sha256": "a" * 64, "source_metadata_sha256": "b" * 64,
            "object_id": "object-17", "object_code": "OBJ-17", "pd_id": "pd-23",
            "pd_number": "ПД-23", "pd_name": "Проект линии", "file_ids": ["file-1"],
            "coordinates": {"crs": None, "axis_order": None, "zone": None},
            "oo.plan_comissioning_date": None,
        }
        result = build_structured_facts(extracted, [], project_metadata=metadata)
        date_fact = next(item for item in result["facts"] if item["field_key"] == "commissioning.date")
        self.assertEqual(date_fact["status"], "not_found")
        self.assertIsNone(date_fact["normalized_value"])
        self.assertIn("metadata:record-42", date_fact["searched_source_ids"])
        self.assertTrue(any(
            issue["code"] == "FACT_NOT_FOUND" and "/facts/" in issue["affected_paths"][0]
            for issue in result["review_issues"]
        ))

    def test_metadata_must_be_scoped_to_the_same_pdf(self):
        extracted = {
            "document": {"path": "plan.pdf", "sha256": "a" * 64, "page_count": 1},
            "review_issues": [],
        }
        metadata = {"source_document_sha256": "b" * 64}
        with self.assertRaisesRegex(ValueError, "does not match extracted PDF"):
            build_structured_facts(extracted, [], project_metadata=metadata)

    def test_geometry_requires_metadata_before_candidate_resolution_can_select(self):
        from dataclasses import replace
        extracted = {
            "document": {"path": "plan.pdf", "sha256": "a" * 64, "page_count": 1},
            "review_issues": [],
        }
        native = replace(PROVENANCE, method="direct_text")
        geometry_candidate = replace(
            candidate("X=335573.2794", "335573.2794", "coordinate"),
            provenance=(native,),
        )
        group = FactGroup(
            field_key="geometry.source_x", entity_hint="support:108",
            candidates=(geometry_candidate,), resolution_status="review_required",
            rule_id="source_precedence.v1", selected_candidate_index=None,
        )
        metadata = {
            "schema_version": "1.0.0", "source_system": "AIS_KS",
            "source_record_id": "record-42", "retrieved_at": "2026-10-07T12:00:00+03:00",
            "source_document_sha256": "a" * 64, "source_metadata_sha256": "b" * 64,
            "object_id": "object-17", "object_code": "OBJ-17", "pd_id": "pd-23",
            "pd_number": "ПД-23", "pd_name": "Проект линии", "file_ids": ["file-1"],
            "coordinates": {"crs": "WGS-84", "axis_order": "XY", "zone": None},
            "oo.plan_comissioning_date": None,
        }

        result = build_structured_facts(extracted, [group], project_metadata=metadata)
        fact = next(item for item in result["facts"] if item["field_key"] == "geometry.source_x")
        self.assertEqual(fact["status"], "present")
        self.assertEqual(fact["normalized_value"], "335573.2794")

        metadata["coordinates"] = {"crs": None, "axis_order": None, "zone": None}
        unapproved = build_structured_facts(extracted, [group], project_metadata=metadata)
        unapproved_fact = next(item for item in unapproved["facts"]
                               if item["field_key"] == "geometry.source_x")
        self.assertEqual(unapproved_fact["status"], "unresolved")
        self.assertEqual(unapproved_fact["resolution"]["status"], "review_required")
        self.assertIsNone(unapproved_fact["normalized_value"])

    def test_entities_keep_document_line_support_and_unbound_component_links_explicit(self):
        support_provenance = Provenance(
            document_sha256="b" * 64, page=1, bbox_px=(1, 2, 3, 4),
            method="ocr", engine="PaddleOCR", config={}, render_dpi=150,
        )
        line = FactGroup(
            field_key="length.route_km", entity_hint="line:1",
            candidates=(Candidate(
                raw_value="43 м", normalized_value="0.043", unit="km",
                semantic_type="route_length", source_role="working_plan",
                provenance=(support_provenance,), ocr_confidence=0.9, context_confidence=0.8,
            ),),
            resolution_status="selected", selected_candidate_index=0,
        )
        support = FactGroup(
            field_key="support.local_id", entity_hint="support:78",
            candidates=(Candidate(
                raw_value="опора 78", normalized_value="78", unit=None,
                semantic_type="support_reference", source_role="working_plan",
                provenance=(support_provenance,), ocr_confidence=0.9, context_confidence=0.8,
            ),),
            resolution_status="selected", selected_candidate_index=0,
        )
        extracted = {
            "document": {"path": "plan.pdf", "sha256": "b" * 64, "page_count": 1},
            "pages": [{
                "page": 1,
                "classification": [{"label": "support_type_reference"}],
                "ocr": {"engine": "PaddleOCR", "blocks": [
                    {"text": "Типовая схема опоры СВ-95", "bbox_px": [1, 2, 3, 4]},
                ]},
            }],
            "review_issues": [],
        }

        result = build_structured_facts(extracted, [line, support])
        require_valid("structured_facts", result)
        entities = {entity["entity_id"]: entity for entity in result["entities"]}

        project_id = f"project:doc:{'b' * 64}"
        self.assertEqual(entities[project_id]["entity_type"], "project")
        self.assertEqual(entities["line:1"]["parent_entity_id"], project_id)
        self.assertIsNone(entities["support:78"]["parent_entity_id"])
        self.assertEqual(entities["support:78"]["identifiers"], [{
            "kind": "source_support_reference", "value": "78", "status": "unresolved",
        }])
        component = next(entity for entity in entities.values() if entity["entity_type"] == "unbound_component")
        self.assertIsNone(component["parent_entity_id"])
        self.assertEqual(component["status"], "unresolved")

    def test_metadata_object_and_pd_form_a_distinct_project_entity(self):
        extracted = {
            "document": {"path": "plan.pdf", "sha256": "a" * 64, "page_count": 1},
            "review_issues": [],
        }
        metadata = {
            "schema_version": "1.0.0", "source_system": "AIS_KS",
            "source_record_id": "record-42", "retrieved_at": "2026-10-07T12:00:00+03:00",
            "source_document_sha256": "a" * 64, "source_metadata_sha256": "b" * 64,
            "object_id": "object-17", "object_code": "OBJ-17", "pd_id": "pd-23",
            "pd_number": "ПД-23", "pd_name": "Проект линии", "file_ids": ["file-1"],
            "coordinates": {"crs": None, "axis_order": None, "zone": None},
            "oo.plan_comissioning_date": None,
        }
        result = build_structured_facts(extracted, [], project_metadata=metadata)
        self.assertIn("project:object-17:pd:pd-23", {item["entity_id"] for item in result["entities"]})

    def test_runtime_customer_decisions_and_open_review_items_are_persisted(self):
        extracted = {
            "document": {"path": "plan.pdf", "sha256": "a" * 64, "page_count": 1},
            "review_issues": [],
        }
        context = {
            "applied_customer_decisions": [{
                "decision_id": "customer-answer-5", "answer_number": 5,
                "source_document": "Ответы.docx", "scope": {"pages": [8]},
                "rule_ids": ["supports.poster-list-mismatch"],
                "rules": [{"rule_id": "supports.poster-list-mismatch", "outcome": "open",
                           "statement": "preserve mismatch"}],
                "applicable_pages": [8],
            }],
            "review_issues": [{
                "code": "CUSTOMER_DECISION_REVIEW_REQUIRED", "severity": "warning",
                "status": "open", "decision_id": "customer-answer-5",
                "rule_id": "supports.poster-list-mismatch", "page": 8,
                "message": "preserve mismatch",
            }],
        }
        result = build_structured_facts(
            extracted, [], customer_decision_context=context
        )
        require_valid("structured_facts", result)
        self.assertEqual(result["applied_customer_decisions"], context["applied_customer_decisions"])
        self.assertIn(context["review_issues"][0], result["review_issues"])

    def test_not_found_fact_has_review_issue_and_searched_sources(self):
        group = FactGroup(
            field_key="geometry.crs",
            entity_hint="line:1",
            candidates=(),
            resolution_status="not_found",
            searched_source_ids=("page-1", "page-2"),
        )
        extracted = {
            "document": {"path": "plan.pdf", "sha256": "a" * 64, "page_count": 2},
            "review_issues": [],
        }

        result = build_structured_facts(extracted, [group])

        self.assertEqual(result["facts"][0]["status"], "not_found")
        self.assertEqual(result["facts"][0]["searched_source_ids"], ["page-1", "page-2"])
        self.assertEqual(result["review_issues"][0]["code"], "FACT_NOT_FOUND")

    def test_chulpanovo_derivation_is_recorded_but_sip4_is_not_derived(self):
        route = FactGroup(
            field_key="length.route_km",
            entity_hint="line:1",
            candidates=(candidate("0.043 км", "0.043", "route_length", unit="km"),),
            resolution_status="selected",
            selected_candidate_index=0,
        )
        grouped = FactGroup(
            field_key="conductor.mark",
            entity_hint="line:1",
            candidates=(candidate("СИП-3 3×(1×70)", "СИП-3 1х70", "conductor_mark"),),
            resolution_status="selected",
            selected_candidate_index=0,
        )
        phases = FactGroup(
            field_key="conductor.phase_conductor_count",
            entity_hint="line:1",
            candidates=(candidate("СИП-3 3×(1×70)", 3, "phase_conductor_count", unit="count"),),
            resolution_status="selected",
            selected_candidate_index=0,
        )
        extracted = {
            "document": {"path": "plan.pdf", "sha256": "a" * 64, "page_count": 1},
            "review_issues": [],
        }

        result = build_structured_facts(
            extracted,
            [route, grouped, phases],
            sag_factor=Decimal("1.02"),
        )

        self.assertEqual(result["derivations"][0]["output_value"], "0.13158")
        self.assertEqual(result["facts"][0]["status"], "present")

    def test_aggregate_spec_without_support_matrix_becomes_unbound_component(self):
        extracted = {
            "document": {"path": "plan.pdf", "sha256": "b" * 64, "page_count": 1},
            "pages": [{
                "page": 26,
                "classification": [
                    {"label": "grounding"},
                    {"label": "support_category_specification"},
                ],
                "ocr": {
                    "engine": "PaddleOCR",
                    "blocks": [
                        {"text": "Спецификация материалов заземления опор",
                         "bbox_px": [396, 58, 930, 85]},
                        {"text": "Круг Ф16, ГОСТ 2590-86",
                         "bbox_px": [208, 263, 443, 291]},
                    ],
                },
                "tables": [{
                    "table_id": "grounding-p26",
                    "status": "review_required",
                    "logical_rows": [{
                        "row": 0,
                        "values": {"material": "Круг Ф16", "quantity": "3", "unit": "м"},
                    }],
                }],
            }],
            "review_issues": [],
        }

        result = build_structured_facts(extracted, [])
        require_valid("structured_facts", result)

        self.assertEqual(len(result["unbound_components"]), 1)
        component = result["unbound_components"][0]
        self.assertEqual(component["entity_type"], "unbound_component")
        self.assertEqual(component["binding_status"], "unbound")
        self.assertEqual(component["unbound_reason"],
                         "support_category_without_individual_parent")
        self.assertIsNone(component["parent_entity_id"])
        self.assertEqual(component["raw_rows"][0]["values"]["quantity"], "3")
        self.assertEqual(component["evidence"][1]["bbox_px"], [208, 263, 443, 291])
        self.assertNotIn("support_id", component)
        self.assertNotIn("category", component)
        self.assertEqual(result["review_issues"][-1]["code"],
                         "UNBOUND_COMPONENT_PARENT_UNKNOWN")

    def test_explicit_support_matrix_is_not_collapsed_to_unbound_aggregate(self):
        extracted = {
            "document": {"path": "plan.pdf", "sha256": "c" * 64, "page_count": 1},
            "pages": [{
                "page": 9,
                "classification": [{"label": "support_material_matrix"}],
                "ocr": {"blocks": [{"text": "Матрица опор и материалов",
                                     "bbox_px": [1, 2, 100, 20]}]},
            }],
            "review_issues": [],
        }

        result = build_structured_facts(extracted, [])

        self.assertEqual(result["unbound_components"], [])

    def test_unbound_component_keeps_spatial_rows_when_no_layout_is_configured(self):
        extracted = {
            "document": {"path": "plan.pdf", "sha256": "e" * 64, "page_count": 1},
            "pages": [{
                "page": 26,
                "classification": [{"label": "specification"}],
                "ocr": {"engine": "PaddleOCR", "blocks": [
                    {"text": "Позиция", "bbox_px": [0, 100, 60, 120]},
                    {"text": "Наименование", "bbox_px": [90, 100, 190, 120]},
                    {"text": "Ед. изм.", "bbox_px": [240, 100, 290, 120]},
                    {"text": "Кол-во", "bbox_px": [300, 100, 360, 120]},
                    {"text": "1", "bbox_px": [10, 140, 20, 160]},
                    {"text": "Круг Ф16", "bbox_px": [90, 140, 160, 160]},
                    {"text": "м", "bbox_px": [250, 140, 270, 160]},
                    {"text": "3", "bbox_px": [320, 140, 330, 160]},
                ]},
            }],
            "review_issues": [],
        }

        result = build_structured_facts(extracted, [])
        require_valid("structured_facts", result)

        component = result["unbound_components"][0]
        self.assertIsNone(component["parent_entity_id"])
        self.assertEqual(len(component["raw_rows"]), 1)
        self.assertEqual(component["raw_rows"][0]["table_status"],
                         "spatial_cluster_review_required")
        self.assertIn("Круг Ф16", component["raw_rows"][0]["values"]["raw_text"])
        self.assertIn("3", component["raw_rows"][0]["values"]["raw_text"])
        self.assertNotIn("quantity", component["raw_rows"][0]["values"])
        self.assertNotIn("unit", component["raw_rows"][0]["values"])

    def test_malformed_optional_page_metadata_falls_back_to_classifier_evidence(self):
        extracted = {
            "document": {"path": "plan.pdf", "sha256": "d" * 64, "page_count": 1},
            "pages": [{
                "page": 1,
                "classification": [{
                    "label": "specification",
                    "evidence": [{"page": 1, "source": "ocr",
                                  "text": "Спецификация материалов",
                                  "bbox_px": [10, 20, 100, 40]}],
                }],
                "ocr": {"blocks": ["not-a-block"]},
                "tables": ["not-a-table"],
            }],
            "review_issues": [],
        }

        result = build_structured_facts(extracted, [])

        self.assertEqual(len(result["unbound_components"]), 1)
        component = result["unbound_components"][0]
        self.assertEqual(component["raw_rows"], [])
        self.assertEqual(component["evidence"][0]["raw_text"],
                         "Спецификация материалов")


if __name__ == "__main__":
    unittest.main()
