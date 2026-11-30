"""Conservative numeric OCR consensus tests (unittest discovery)."""
import copy
import json
import os
from pathlib import Path
import tempfile
import unittest
from ai36_pdf.numeric_cell_ocr import select_consensus, verify_numeric_cells
from ai36_pdf.logical_engineering_rows import reconstruct_engineering_rows


class NumericConsensusTests(unittest.TestCase):
    def test_verified_value_is_separate_from_unchanged_raw_quantity(self):
        from ai36_pdf.numeric_cell_ocr import annotate_numeric_rows
        rows=[{'page':28,'status':'conflicting_ocr_quantity','unit_raw':'м','scope':'equipment',
               'quantity_raw':'15','quantity_evidence':[{'raw_text':'15','bbox_px':[1,2,3,4],
                   'prior_readings':[{'raw_text':'1,5','bbox_px':[1,2,3,4]}]}]}]
        reports=[{'page':28,'bbox_px':[1,2,3,4],'selected_value':'1,5','attempts':[]}]
        before=copy.deepcopy(rows)
        updated=annotate_numeric_rows(rows,reports)
        self.assertEqual(rows,before)
        self.assertEqual(updated[0]['quantity_raw'],'15')
        self.assertEqual(updated[0]['verified_quantity_raw'],'1,5')
        self.assertEqual(updated[0]['status'],'numeric_consensus_verified')

    def test_different_images_must_agree_with_source(self):
        attempts = [dict(value='1,5', image_sha256='a', preprocess={'mode': 'gray'}),
                    dict(value='1.5', image_sha256='b', preprocess={'mode': 'threshold'})]
        self.assertEqual(select_consensus(['15', '1,5'], attempts), '1,5')
        self.assertIsNone(select_consensus(['15'], attempts))
        self.assertIsNone(select_consensus(['15', '1,5'], [attempts[0], attempts[0]]))

    def test_tie_does_not_select_even_when_both_are_source_candidates(self):
        attempts = [dict(value=value, image_sha256=str(i), preprocess={'view': i})
                    for i, value in enumerate(['1', '1', '7', '7'])]
        self.assertIsNone(select_consensus(['1', '7'], attempts))

    def test_whole_output_must_be_numeric_without_decimal_insertion(self):
        for output in ['15,', '1 5', '1,5\n15', '', 'O.5']:
            attempts = [dict(value=output, image_sha256=str(i), preprocess={'view': i})
                        for i in range(2)]
            self.assertIsNone(select_consensus(['1,5', '15'], attempts))

    def test_config_only_or_identical_preprocessing_is_not_independent(self):
        attempts = [dict(value='1', image_sha256=str(i), preprocess={'mode': 'gray'},
                         config={'psm': i}) for i in range(2)]
        self.assertIsNone(select_consensus(['1', '7'], attempts))

    @unittest.skipUnless(os.environ.get('AI36_NUMERIC_OCR_FIXTURE'),
                         'Set AI36_NUMERIC_OCR_FIXTURE to refined extracted JSON')
    def test_real_optional_fixture_checkpoints_and_no_mutation(self):
        fixture = Path(os.environ['AI36_NUMERIC_OCR_FIXTURE'])
        extracted = json.loads(fixture.read_text())
        rows = reconstruct_engineering_rows(extracted)
        before = copy.deepcopy((extracted, rows))
        with tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR')) as directory:
            reports = verify_numeric_cells(extracted, rows, output_dir=directory)
            self.assertEqual(len(reports), 5)
            self.assertEqual((extracted, rows), before)
            self.assertEqual(reports, verify_numeric_cells(extracted, rows, output_dir=directory))
            self.assertEqual(len(list(Path(directory).glob('*.json'))), 20)
            for report in reports:
                self.assertIn(report['selected_value'], [None] + report['candidates'])
                self.assertEqual(len(report['attempts']), 4)
                for attempt in report['attempts']:
                    self.assertEqual(attempt['config']['whitelist'], '0123456789,.')
            checkpoint = next(Path(directory).glob('*.json'))
            stored = json.loads(checkpoint.read_text())
            stored['attempt']['output'] = '999'
            checkpoint.write_text(json.dumps(stored))
            with self.assertRaisesRegex(ValueError, 'integrity'):
                verify_numeric_cells(extracted, rows, output_dir=directory)


if __name__ == '__main__':
    unittest.main()
