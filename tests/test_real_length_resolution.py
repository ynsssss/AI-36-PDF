"""Real regression: the ТЭП table plus the plan drawing confirm the length.

Chulpanovo page 22 carries the construction length in a table row that OCR split
across three blocks; page 32 carries the same value on the plan drawing. Only
the pair makes the length acceptable, and the explicit `3×(1×…)` construction
then allows the approved wire-length formula.
"""

import json
import unittest
from decimal import Decimal
from pathlib import Path

from ai36_pdf.candidates import merge_candidate_groups
from ai36_pdf.structured_facts import build_structured_facts
from ai36_pdf.validation import require_valid

DOCUMENT_PATH = (
    Path(__file__).resolve().parents[1]
    / "artifacts/chulpanovo/extracted_document.p8_22_32.json"
)

GOLDEN_ROUTE = "0.043"
GOLDEN_WIRE = "0.13158"  # 0.043 × 3 × 1.02


class RealLengthResolutionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not DOCUMENT_PATH.is_file():
            raise unittest.SkipTest("bounded OCR run with the ТЭП grid has not run yet")
        cls.document = json.loads(DOCUMENT_PATH.read_text("utf-8"))
        require_valid("extracted_document", cls.document)
        cls.payload = build_structured_facts(
            cls.document, merge_candidate_groups(cls.document), sag_factor=Decimal("1.02"))
        require_valid("structured_facts", cls.payload)
        cls.facts = {item["fact_id"]: item for item in cls.payload["facts"]}

    def test_document_carries_a_reconstructed_tep_table(self):
        pages = [page for page in self.document["pages"] if page.get("tables")]
        self.assertTrue(pages, "page 22 must carry a reconstructed table")
        self.assertEqual(pages[0]["page"], 22)
        row = pages[0]["tables"][0]["logical_rows"][1]["values"]
        self.assertEqual(row["unit"], "м")
        self.assertEqual(row["value"], "43")

    def test_table_row_and_plan_reading_both_become_candidates(self):
        route = self.facts["length.route_km:line:1"]
        self.assertGreaterEqual(len(route["candidates"]), 2,
                                "table row and plan reading must both be kept")
        pages = {item["page"] for item in route["provenance"]}
        self.assertIn(22, pages)
        self.assertIn(32, pages)
        values = {candidate["normalized_value"] for candidate in route["candidates"]}
        self.assertEqual(values, {GOLDEN_ROUTE})

    def test_length_matches_the_golden_value_and_is_writeable(self):
        route = self.facts["length.route_km:line:1"]
        self.assertEqual(route["status"], "present")
        self.assertEqual(route["normalized_value"], GOLDEN_ROUTE)
        self.assertEqual(route["unit"], "km")

    def test_approved_formula_fires_and_reproduces_the_golden_wire_length(self):
        wire = self.facts.get("length.wire_km:line:1")
        self.assertIsNotNone(wire, "grouped single-conductor construction must derive")
        self.assertEqual(wire["status"], "derived")
        self.assertEqual(wire["normalized_value"], GOLDEN_WIRE)
        self.assertTrue(self.payload["derivations"])
        derivation = self.payload["derivations"][0]
        self.assertEqual(derivation["formula_id"], "wire_length.grouped_single_conductors")
        self.assertEqual(derivation["output_value"], GOLDEN_WIRE)
        # The derivation must name the reading that authorised it, not just the
        # winning mark, so an auditor can see the explicit `3×(1×…)` evidence.
        self.assertEqual(derivation["inputs"]["wire_mark"], "СИП-3 1х70")
        self.assertIn("3x(1x70)", str(derivation["inputs"].get("construction_raw", "")))
        self.assertEqual(derivation["inputs"]["sag_factor"], "1.02")
        self.assertEqual(derivation["inputs"]["phase_conductor_count"], 3)

    def test_unresolved_domain_decisions_stay_unresolved(self):
        """Confirming the length must not unlock coordinates or support numbers."""
        self.assertEqual(self.facts["geometry.source_y:support:unknown"]["status"], "conflict")
        self.assertIsNone(self.facts["geometry.source_y:support:unknown"]["normalized_value"])
        self.assertEqual(self.facts["support.local_id:support:108"]["status"], "unresolved")
        self.assertEqual(self.facts["conductor.phase_conductor_count:line:1"]["status"],
                         "unresolved")

    def test_assignment_length_is_not_promoted_over_the_working_plan(self):
        self.assertNotIn("length.assignment_km:line:1",
                         {item["fact_id"] for item in self.payload["facts"]
                          if item["status"] in ("present", "derived")})


if __name__ == '__main__':
    unittest.main()
