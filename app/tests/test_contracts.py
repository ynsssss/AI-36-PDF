import unittest

from ai36pipe.ocr.contracts import (
    Candidate,
    FactGroup,
    Provenance,
    build_extracted_document,
    validate_extracted_document,
)


class ContractValidationTests(unittest.TestCase):
    def test_candidate_keeps_raw_and_normalized_values_with_full_provenance(self):
        provenance = Provenance(
            document_sha256="a" * 64,
            page=32,
            bbox_px=(1415, 435, 1911, 474),
            method="ocr",
            engine="PaddleOCR 3.7.0",
            config={"dpi": 150, "limit": 640},
            render_dpi=150,
        )
        candidate = Candidate(
            raw_value="СИП-3 3x(1x70), L=0.043км",
            normalized_value="СИП-3 1х70",
            unit=None,
            semantic_type="conductor_mark",
            source_role="working_plan",
            provenance=(provenance,),
            ocr_confidence=0.892,
            context_confidence=0.95,
        )
        document = build_extracted_document(
            path="plan.pdf",
            sha256="b" * 64,
            page_count=1,
            fact_groups=(
                FactGroup(
                    field_key="conductor.mark",
                    entity_hint="line:1",
                    candidates=(candidate,),
                    resolution_status="selected",
                    rule_id="source_precedence.v1",
                ),
            ),
        )

        errors = validate_extracted_document(document)

        self.assertEqual(errors, [])
        serialized_candidate = document["fact_groups"][0]["candidates"][0]
        self.assertEqual(serialized_candidate["raw_value"], "СИП-3 3x(1x70), L=0.043км")
        self.assertEqual(serialized_candidate["normalized_value"], "СИП-3 1х70")
        self.assertEqual(serialized_candidate["provenance"][0]["page"], 32)
        self.assertEqual(serialized_candidate["provenance"][0]["bbox_px"], [1415, 435, 1911, 474])
        self.assertEqual(serialized_candidate["provenance"][0]["render_dpi"], 150)

    def test_not_found_requires_searched_source_ids(self):
        document = build_extracted_document(
            path="plan.pdf",
            sha256="b" * 64,
            page_count=1,
            fact_groups=(
                FactGroup(
                    field_key="geometry.crs",
                    entity_hint="line:1",
                    candidates=(),
                    resolution_status="not_found",
                ),
            ),
        )

        errors = validate_extracted_document(document)

        self.assertIn("fact_groups[0].resolution.searched_source_ids is required for not_found", errors)

    def test_conflict_requires_two_candidates(self):
        document = build_extracted_document(
            path="plan.pdf",
            sha256="b" * 64,
            page_count=1,
            fact_groups=(
                FactGroup(
                    field_key="length.route_km",
                    entity_hint="line:1",
                    candidates=(),
                    resolution_status="conflict",
                ),
            ),
        )

        errors = validate_extracted_document(document)

        self.assertIn("fact_groups[0].candidates must contain at least two items for conflict", errors)

    def test_invalid_provenance_confidence_is_reported(self):
        provenance = Provenance(
            document_sha256="c" * 64,
            page=1,
            bbox_px=None,
            method="ocr",
            engine=None,
            config={},
            render_dpi=150,
        )
        candidate = Candidate(
            raw_value="1",
            normalized_value=1,
            unit="count",
            semantic_type="quantity",
            source_role="table",
            provenance=(provenance,),
            ocr_confidence=1.5,
            context_confidence=0.2,
        )
        document = build_extracted_document(
            path="plan.pdf",
            sha256="b" * 64,
            page_count=1,
            fact_groups=(
                FactGroup(
                    field_key="support.quantity",
                    entity_hint="support:1",
                    candidates=(candidate,),
                    resolution_status="selected",
                ),
            ),
        )

        errors = validate_extracted_document(document)

        self.assertIn("fact_groups[0].candidates[0].ocr_confidence must be between 0 and 1", errors)


if __name__ == "__main__":
    unittest.main()
