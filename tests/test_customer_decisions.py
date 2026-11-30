"""Customer decisions remain explicit and scoped to their evidence."""

import unittest

from ai36_pdf.decision_rules import (
    decision_context_for_document,
    decisions_for_document,
    decisions_for_workbook,
    load_customer_decisions,
)
from ai36_pdf.validation import validate_payload


HAVAN_SHA256 = "161c0310679bc018945aa070d5f794c8161ffca4011c341acea76dadcc808594"
CHULPANOVO_SHA256 = "e61ade0bac2e494c2872dedc8159deb1f3e1c73ba0b7d0092965d9566a36442a"
HAVAN_WORKBOOK_SHA256 = "39c0308bc49fe7a1de0538b09a980f77d2fa7b94b0c342367544ed8b120c6401"
CANONICAL_WORKBOOK_SHA256 = "a6f837b4b89a8171b3ff028b16cb0c5e215bc13288de6bf23a59c8b9bb9b9bde"


class CustomerDecisionTests(unittest.TestCase):
    def test_nine_answers_are_saved_with_evidence_and_scoped_rules(self):
        payload = load_customer_decisions()
        self.assertEqual(validate_payload("customer_decisions", payload), [])
        self.assertEqual(payload["schema_version"], "1.0.0")
        self.assertEqual(payload["source_document"], "Ответы.docx")
        self.assertEqual(len(payload["decisions"]), 9)
        self.assertEqual({item["answer_number"] for item in payload["decisions"]},
                         set(range(1, 10)))
        for item in payload["decisions"]:
            with self.subTest(answer=item["answer_number"]):
                self.assertTrue(item["customer_text"])
                self.assertTrue(item["rule_ids"])
                self.assertTrue(item["evidence"])
                self.assertTrue(item["scope"]["kind"])

    def test_havan_decisions_do_not_leak_into_chulpanovo(self):
        havan_p26 = decisions_for_document(HAVAN_SHA256, page=26)
        chulpanovo_p36 = decisions_for_document(CHULPANOVO_SHA256, page=36)
        havan_ids = {item["decision_id"] for item in havan_p26}
        chulpanovo_ids = {item["decision_id"] for item in chulpanovo_p36}
        self.assertIn("customer-answer-7", havan_ids)
        self.assertNotIn("customer-answer-7", chulpanovo_ids)
        self.assertIn("customer-answer-9", chulpanovo_ids)
        self.assertNotIn("customer-answer-9", havan_ids)

    def test_document_decisions_require_matching_document_and_page_scope(self):
        p8 = {item["decision_id"] for item in decisions_for_document(HAVAN_SHA256, page=8)}
        p24 = {item["decision_id"] for item in decisions_for_document(HAVAN_SHA256, page=24)}
        other = {item["decision_id"] for item in decisions_for_document("f" * 64, page=8)}
        self.assertIn("customer-answer-5", p8)
        self.assertNotIn("customer-answer-6", p8)
        self.assertIn("customer-answer-6", p24)
        self.assertNotIn("customer-answer-5", p24)
        self.assertNotIn("customer-answer-5", other)
        self.assertIn("customer-answer-3", other)  # explicitly global CRS policy
        self.assertIn("customer-answer-4", other)  # explicitly global metadata source policy

    def test_only_explicitly_global_decisions_apply_without_page_evidence(self):
        ids = {item["decision_id"] for item in decisions_for_document("f" * 64)}
        self.assertEqual(ids, {"customer-answer-3", "customer-answer-4"})

    def test_runtime_context_carries_exact_pages_and_surfaces_open_rules(self):
        context = decision_context_for_document(
            HAVAN_SHA256, evidence_pages=[8, 24, 26, 27, 36]
        )
        decisions = {item["decision_id"]: item for item in context["applied_customer_decisions"]}
        self.assertEqual(set(decisions), {
            "customer-answer-3", "customer-answer-4", "customer-answer-5",
            "customer-answer-6", "customer-answer-7", "customer-answer-8",
        })
        self.assertEqual(decisions["customer-answer-5"]["applicable_pages"], [8])
        self.assertEqual(decisions["customer-answer-6"]["applicable_pages"], [24])
        self.assertEqual(decisions["customer-answer-8"]["applicable_pages"], [27])
        open_rules = {(issue["decision_id"], issue["rule_id"], issue.get("page"))
                      for issue in context["review_issues"]}
        self.assertIn(("customer-answer-5", "supports.poster-list-mismatch", 8), open_rules)
        self.assertIn(("customer-answer-6", "havan.page24-unbound-specification", 24), open_rules)
        self.assertIn(("customer-answer-8", "havan.page27-support-allocation-open", 27), open_rules)

        other = decision_context_for_document("f" * 64, evidence_pages=[8])
        other_ids = {item["decision_id"] for item in other["applied_customer_decisions"]}
        self.assertEqual(other_ids, {"customer-answer-3", "customer-answer-4"})

    def test_page_scoped_decision_is_not_applicable_to_other_pages(self):
        p27_ids = {item["decision_id"] for item in
                   decisions_for_document(HAVAN_SHA256, page=27)}
        p26_ids = {item["decision_id"] for item in
                   decisions_for_document(HAVAN_SHA256, page=26)}
        self.assertIn("customer-answer-8", p27_ids)
        self.assertNotIn("customer-answer-8", p26_ids)

    def test_page_scoped_decisions_are_not_returned_without_a_page(self):
        ids = {item["decision_id"] for item in decisions_for_document(HAVAN_SHA256)}
        self.assertNotIn("customer-answer-5", ids)
        self.assertNotIn("customer-answer-6", ids)
        self.assertNotIn("customer-answer-7", ids)
        self.assertNotIn("customer-answer-8", ids)

    def test_example_material_rule_requires_matching_workbook_sheet_and_cell(self):
        self.assertEqual(
            [item["decision_id"] for item in decisions_for_workbook(CANONICAL_WORKBOOK_SHA256)],
            ["customer-answer-1"],
        )
        self.assertEqual(decisions_for_workbook("f" * 64), [])
        matched = decisions_for_workbook(
            CANONICAL_WORKBOOK_SHA256, sheet="ВЛ-0,4кВ", cell="AL6"
        )
        self.assertEqual([item["decision_id"] for item in matched], ["customer-answer-2"])
        self.assertEqual(
            decisions_for_workbook(HAVAN_WORKBOOK_SHA256, sheet="ВЛ-6-10кВ", cell="AL6"),
            [],
        )
        self.assertEqual(
            decisions_for_workbook(HAVAN_WORKBOOK_SHA256, sheet="ВЛ-0,4кВ", cell="AL6"),
            [],
        )
        self.assertEqual(
            [item["decision_id"] for item in decisions_for_workbook(
                HAVAN_WORKBOOK_SHA256, sheet="ВЛ-0,4кВ", cell="AL7"
            )],
            ["customer-answer-2"],
        )
        self.assertEqual(
            [item["decision_id"] for item in decisions_for_workbook(
                HAVAN_WORKBOOK_SHA256, sheet="ВЛ-0,4кВ", cell="Z7"
            )],
            ["customer-answer-7"],
        )

    def test_support_grounding_and_type_decisions_are_bound_to_their_workbook_cells(self):
        self.assertEqual(
            [item["decision_id"] for item in decisions_for_workbook(
                HAVAN_WORKBOOK_SHA256, sheet="ВЛ-0,4кВ", cell="N5"
            )],
            ["customer-answer-5"],
        )
        self.assertEqual(
            [item["decision_id"] for item in decisions_for_workbook(
                CANONICAL_WORKBOOK_SHA256, sheet="ВЛ-0,4кВ", cell="U6"
            )],
            ["customer-answer-6"],
        )
        self.assertEqual(
            [item["decision_id"] for item in decisions_for_workbook(
                HAVAN_WORKBOOK_SHA256, sheet="ВЛ-0,4кВ", cell="Z7"
            )],
            ["customer-answer-7"],
        )
        self.assertEqual(
            [item["decision_id"] for item in decisions_for_workbook(
                CANONICAL_WORKBOOK_SHA256, sheet="ВЛ-6-10кВ", cell="Z13"
            )],
            ["customer-answer-9"],
        )
        self.assertEqual(
            decisions_for_workbook(HAVAN_WORKBOOK_SHA256, sheet="ВЛ-6-10кВ", cell="U6"),
            [],
        )

    def test_customer_answers_are_kept_verbatim(self):
        decisions = {item["answer_number"]: item for item in load_customer_decisions()["decisions"]}
        self.assertEqual(
            decisions[6]["customer_text"],
            "хороший вопрос, вообще судя по проекту тут только поры СВ-95 устанавливаются, "
            "но зачем-то на этой странице и другие типы отразили, возможно типовую схему сделали, "
            "чтобы потом можно было ее под другие проекты с другими типами опор применять, "
            "в нашем случае СВ-95.",
        )

    def test_example_material_rules_are_not_promoted_to_global_rules(self):
        ids = {item["decision_id"] for item in
               decisions_for_document("f" * 64, page=1)}
        self.assertNotIn("customer-answer-2", ids)


if __name__ == "__main__":
    unittest.main()
