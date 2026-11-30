import copy
import json
import tempfile
import unittest
from pathlib import Path

from ai36_pdf.cli import main
from ai36_pdf.validation import validate_payload


class ValidationTests(unittest.TestCase):
    def test_cli_refuses_input_output_alias_before_processing(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / 'input.json'
            source.write_text('{"original": true}')
            with self.assertRaisesRegex(ValueError, 'exists|distinct'):
                main(['resolve', str(source), '--output', str(source)])
            self.assertEqual(source.read_text(), '{"original": true}')

    def test_validate_command_returns_nonzero_for_invalid_contract(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / 'input.json'
            source.write_text('{}')
            self.assertEqual(main(['validate', 'structured_facts', str(source)]), 1)

    def test_semantics_rejects_missing_pages_and_out_of_range_selection(self):
        payload = {
            'schema_version': '1.0',
            'document': {'path': 'x.pdf', 'sha256': 'a' * 64, 'page_count': 1},
            'pages': [], 'fact_groups': [], 'review_issues': [],
        }
        self.assertTrue(any('pages' in error for error in validate_payload('extracted_document', payload)))

    def test_structured_facts_rejects_non_null_without_provenance(self):
        payload = {
            'schema_version': '1.0',
            'document': {'path': 'x.pdf', 'sha256': 'a' * 64, 'page_count': 1},
            'facts': [{'fact_id': 'x', 'field_key': 'length.route_km',
                       'entity_id': 'line:1', 'status': 'present',
                       'raw_value': '43 м', 'normalized_value': '0.043',
                       'unit': 'km', 'provenance': [], 'candidates': []}],
            'derivations': [], 'review_issues': [],
        }
        self.assertTrue(any('provenance' in error for error in validate_payload('structured_facts', payload)))

    def test_resolve_rejects_malformed_input_before_writing(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / 'input.json'
            target = Path(tmp) / 'output.json'
            source.write_text(json.dumps({
                'schema_version': 'WRONG',
                'document': {'path': 'x.pdf', 'sha256': 'a' * 64, 'page_count': 1},
                'pages': [], 'fact_groups': [], 'review_issues': [],
            }))
            with self.assertRaisesRegex(ValueError, 'schema_version'):
                main(['resolve', str(source), '--output', str(target)])
            self.assertFalse(target.exists())


if __name__ == '__main__':
    unittest.main()
