from decimal import Decimal
import unittest

from ai36_pdf.contracts import Candidate, Provenance
from ai36_pdf.rules import (
    derive_wire_length,
    normalize_length,
    normalize_wire_mark,
    resolve_fact_group,
)


def candidate(raw, normalized, source_role):
    return Candidate(
        raw_value=raw,
        normalized_value=normalized,
        unit="km",
        semantic_type="route_length",
        source_role=source_role,
        provenance=(
            Provenance(
                document_sha256="d" * 64,
                page=1,
                bbox_px=(0, 0, 10, 10),
                method="direct_text",
                engine="fake",
                config={},
                render_dpi=150,
            ),
        ),
        ocr_confidence=0.9,
        context_confidence=0.9,
    )


class RuleTests(unittest.TestCase):
    def test_trailing_zeros_do_not_make_two_readings_differ(self):
        """'0.040 км' and 'L=40м' are the same length, not two readings.

        Decimal keeps significant zeros, so the two normalize to '0.040' and
        '0.04'. Comparing them as strings would report a conflict and refuse
        to let a prose reading corroborate a plan callout.
        """
        from dataclasses import replace
        prose = candidate('0.040 км', '0.040', 'document_text')
        plan = candidate('L=40м', '0.04', 'working_plan')
        plan = replace(plan, provenance=(replace(plan.provenance[0],
                                                 page=29, method='ocr'),))
        prose = replace(prose, provenance=(replace(prose.provenance[0],
                                                  page=13, method='ocr'),))
        group = resolve_fact_group(field_key='length.route_km', entity_hint='line:1',
                                   candidates=[prose, plan])
        self.assertEqual(group.resolution_status, 'selected')
        self.assertIsNotNone(group.selected_candidate_index)
        winner = group.candidates[group.selected_candidate_index]
        self.assertEqual(winner.source_role, 'working_plan')

    def test_single_ocr_candidate_is_not_approved_by_confidence(self):
        from dataclasses import replace
        value = candidate('43 м', '0.043', 'working_schedule')
        value = replace(value, provenance=(replace(value.provenance[0], method='ocr'),))
        group = resolve_fact_group(field_key='length.route_km', entity_hint='line:1', candidates=[value])
        self.assertEqual(group.resolution_status, 'review_required')
        self.assertIsNone(group.selected_candidate_index)

    def test_cross_page_ocr_agreement_accepts_length_but_not_coordinates(self):
        from dataclasses import replace
        value = candidate('43 м', '0.043', 'working_schedule')
        value = replace(value, provenance=(replace(value.provenance[0], method='ocr'),))
        other = replace(value, provenance=(replace(value.provenance[0], page=2),))
        for field, status in [('length.route_km', 'selected'), ('geometry.source_x', 'review_required')]:
            with self.subTest(field=field):
                group = resolve_fact_group(field_key=field, entity_hint='line:1', candidates=[value, other])
                self.assertEqual(group.resolution_status, status)

    def test_coordinates_are_selected_only_with_explicit_crs_and_xy_contract(self):
        from dataclasses import replace
        value = candidate('335573.2794', '335573.2794', 'working_schedule')
        value = replace(value, provenance=(replace(value.provenance[0], method='direct_text'),))
        unapproved = resolve_fact_group(
            field_key='geometry.source_x', entity_hint='support:108', candidates=[value],
        )
        approved = resolve_fact_group(
            field_key='geometry.source_x', entity_hint='support:108', candidates=[value],
            geometry_authorized=True,
        )
        conflict = resolve_fact_group(
            field_key='geometry.source_x', entity_hint='support:108', candidates=[
                value, replace(value, normalized_value='335573.2795')
            ], geometry_authorized=True,
        )
        self.assertEqual(unapproved.resolution_status, 'review_required')
        self.assertEqual(approved.resolution_status, 'selected')
        self.assertEqual(conflict.resolution_status, 'conflict')

    def test_duplicate_ocr_same_page_is_not_independent_agreement(self):
        from dataclasses import replace
        value = candidate('43 м', '0.043', 'working_schedule')
        value = replace(value, provenance=(replace(value.provenance[0], method='ocr'),))
        group = resolve_fact_group(field_key='length.route_km', entity_hint='line:1', candidates=[value, value])
        self.assertEqual(group.resolution_status, 'review_required')

    def test_nonapproved_group_multiplicity_does_not_derive(self):
        self.assertIsNone(derive_wire_length(route_length_km=Decimal('0.043'),
            wire_mark=normalize_wire_mark('СИП-3 4×(1×70)'), sag_factor=Decimal('1.02')))

    def test_length_normalization_converts_meters_without_float_rounding(self):
        quantity = normalize_length("43 м")

        self.assertEqual(quantity.value, Decimal("0.043"))
        self.assertEqual(quantity.unit, "km")
        self.assertEqual(quantity.raw_value, "43 м")

    def test_grouped_single_conductors_are_normalized_with_separate_multiplicity(self):
        mark = normalize_wire_mark("СИП-3 3×(1×70)")

        self.assertEqual(mark.normalized_mark, "СИП-3 1х70")
        self.assertEqual(mark.phase_conductor_count, 3)
        self.assertTrue(mark.explicit_grouped_single_conductors)

    def test_multicore_sip4_does_not_look_like_three_phase_group(self):
        mark = normalize_wire_mark("СИП-4 4х16")

        self.assertEqual(mark.normalized_mark, "СИП-4 4х16")
        self.assertIsNone(mark.phase_conductor_count)
        self.assertFalse(mark.explicit_grouped_single_conductors)

    def test_working_plan_wins_over_assignment_but_keeps_both_candidates(self):
        group = resolve_fact_group(
            field_key="length.route_km",
            entity_hint="line:1",
            candidates=(
                candidate("0,045 км", "0.045", "assignment"),
                candidate("0,040 км", "0.040", "working_plan"),
            ),
        )

        self.assertEqual(group.resolution_status, "selected")
        self.assertEqual(group.selected_candidate_index, 1)
        self.assertEqual(len(group.candidates), 2)

    def test_same_priority_different_values_remain_conflict(self):
        group = resolve_fact_group(
            field_key="length.route_km",
            entity_hint="line:1",
            candidates=(
                candidate("43 м", "0.043", "working_schedule"),
                candidate("0,044 км", "0.044", "working_schedule"),
            ),
        )

        self.assertEqual(group.resolution_status, "conflict")
        self.assertIsNone(group.selected_candidate_index)

    def test_wire_derivation_requires_explicit_grouped_construction(self):
        derivation = derive_wire_length(
            route_length_km=Decimal("0.043"),
            wire_mark=normalize_wire_mark("СИП-3 3×(1×70)"),
            sag_factor=Decimal("1.02"),
        )

        self.assertIsNotNone(derivation)
        self.assertEqual(derivation.output_value, Decimal("0.13158"))
        self.assertEqual(derivation.formula_id, "wire_length.grouped_single_conductors")
        self.assertEqual(derivation.inputs["phase_conductor_count"], 3)

    def test_wire_derivation_is_not_applied_to_sip4_multicore(self):
        derivation = derive_wire_length(
            route_length_km=Decimal("0.040"),
            wire_mark=normalize_wire_mark("СИП-4 4х16"),
            sag_factor=Decimal("1.02"),
        )

        self.assertIsNone(derivation)


if __name__ == "__main__":
    unittest.main()
