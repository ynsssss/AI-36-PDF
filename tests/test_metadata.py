"""Local project-metadata contract and document-scoping tests."""

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from ai36_pdf.metadata import load_project_metadata
from ai36_pdf.validation import validate_payload


DOCUMENT_SHA256 = "a" * 64


def metadata_payload():
    return {
        "schema_version": "1.0.0",
        "source_system": "AIS_KS",
        "source_record_id": "record-42",
        "retrieved_at": "2026-10-07T12:00:00+03:00",
        "source_document_sha256": DOCUMENT_SHA256,
        "object_id": "object-17",
        "object_code": "OBJ-17",
        "pd_id": "pd-23",
        "pd_number": "ПД-23",
        "pd_name": "Проект линии",
        "file_ids": ["file-1", "file-2"],
        "coordinates": {"crs": "WGS-84", "axis_order": "XY", "zone": None},
        "oo.plan_comissioning_date": "2026-08-14",
    }


class ProjectMetadataTests(unittest.TestCase):
    def test_contract_preserves_literal_date_key_and_explicit_coordinates(self):
        payload = metadata_payload()
        self.assertEqual(validate_payload("project_metadata", payload), [])
        self.assertIn("oo.plan_comissioning_date", payload)
        self.assertNotIn("plan_commissioning_date", payload)

    def test_explicit_null_date_and_unknown_coordinate_metadata_are_valid(self):
        payload = metadata_payload()
        payload["oo.plan_comissioning_date"] = None
        payload["coordinates"] = {"crs": None, "axis_order": None, "zone": None}
        self.assertEqual(validate_payload("project_metadata", payload), [])

    def test_invalid_calendar_date_is_rejected(self):
        payload = metadata_payload()
        payload["oo.plan_comissioning_date"] = "2026-02-30"
        self.assertTrue(validate_payload("project_metadata", payload))

    def test_date_alias_is_rejected(self):
        payload = metadata_payload()
        payload.pop("oo.plan_comissioning_date")
        payload["plan_commissioning_date"] = "2026-08-14"
        self.assertTrue(validate_payload("project_metadata", payload))

    def test_msk16_requires_an_explicit_zone(self):
        payload = metadata_payload()
        payload["coordinates"] = {"crs": "МСК-16", "axis_order": "XY", "zone": None}
        self.assertTrue(validate_payload("project_metadata", payload))

    def test_msk16_rejects_whitespace_zone(self):
        payload = metadata_payload()
        payload["coordinates"] = {"crs": "МСК-16", "axis_order": "XY", "zone": " "}
        self.assertTrue(validate_payload("project_metadata", payload))

    def test_wgs84_does_not_accept_an_msk_zone(self):
        payload = metadata_payload()
        payload["coordinates"]["zone"] = "16"
        self.assertTrue(validate_payload("project_metadata", payload))

    def test_loader_hashes_sidecar_and_requires_matching_pdf(self):
        payload = metadata_payload()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "metadata.json"
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            path.write_bytes(raw)
            loaded = load_project_metadata(path, expected_document_sha256=DOCUMENT_SHA256)
            self.assertEqual(loaded["oo.plan_comissioning_date"], "2026-08-14")
            self.assertEqual(loaded["source_metadata_sha256"], hashlib.sha256(raw).hexdigest())

            with self.assertRaisesRegex(ValueError, "source_document_sha256"):
                load_project_metadata(path, expected_document_sha256="b" * 64)


if __name__ == "__main__":
    unittest.main()
