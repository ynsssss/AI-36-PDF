import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from ai36_pdf.aisks import AISError
from ai36_pdf.aisks_ingest import IngestRun, select_document, build_metadata
from ai36_pdf.metadata import load_project_metadata


ROWS = [{"object_id":"10", "object_code":"TEST", "pd_id":"20", "pd_number":"PD-1", "pd_name":"Test document", "file_id":"30", "file_name":"drawing.pdf", "file_extension":".pdf", "plan_comissioning_date":"2026-10-01"}]


class IngestTests(unittest.TestCase):
    def test_select_requires_explicit_pd_when_multiple(self):
        with self.assertRaises(AISError):
            select_document(ROWS + [{**ROWS[0], "pd_id":"21"}], object_code="TEST")
        chosen = select_document(ROWS + [{**ROWS[0], "pd_id":"21"}], object_code="TEST", pd_id="20")
        self.assertEqual(chosen[0]['pd_id'], '20')

    def test_main_not_mistaken_for_all_attachments(self):
        selected = select_document(ROWS + [{**ROWS[0], 'file_id':'31'}], object_code='TEST')
        payload = build_metadata(selected, document_sha256='a'*64)
        self.assertEqual(payload['file_ids'], [])
        self.assertEqual(payload['coordinates'], {'crs':None, 'axis_order':None, 'zone':None})
        self.assertEqual(payload['oo.plan_comissioning_date'], '2026-10-01')
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'metadata.json'
            path.write_text(json.dumps(payload))
            self.assertEqual(load_project_metadata(path, expected_document_sha256='a'*64)['pd_id'], '20')

    def test_foreign_object_and_conflicting_pd_metadata_rejected(self):
        for rows in [[{**ROWS[0],'object_code':'FOREIGN'}], [ROWS[0],{**ROWS[0],'pd_name':'different'}], []]:
            with self.subTest(rows=rows), self.assertRaises(AISError):
                select_document(rows, object_code='TEST')

    def test_checkpoint_reuses_completed_artifact_and_rejects_tampering(self):
        with tempfile.TemporaryDirectory() as directory:
            calls = []
            def produce(path):
                calls.append(1)
                path.write_bytes(b'first')
            with IngestRun(Path(directory), {'object':'TEST'}) as run:
                run.artifact('test.json', produce)
            with IngestRun(Path(directory), {'object':'TEST'}) as run:
                run.artifact('test.json', produce)
            self.assertEqual(len(calls),1)
            (Path(directory)/'test.json').write_bytes(b'changed')
            with self.assertRaises(AISError):
                with IngestRun(Path(directory), {'object':'TEST'}) as run:
                    run.artifact('test.json', produce)

    def test_changed_context_unrecorded_file_and_concurrency_are_blocked(self):
        with tempfile.TemporaryDirectory() as directory:
            with IngestRun(Path(directory), {'a':1}):
                with self.assertRaises(AISError):
                    with IngestRun(Path(directory), {'a':1}):
                        pass
            with self.assertRaises(AISError):
                with IngestRun(Path(directory), {'a':2}):
                    pass
            (Path(directory)/'unrecorded').write_text('keep')
            with IngestRun(Path(directory), {'a':1}) as run:
                with self.assertRaises(AISError):
                    run.artifact('unrecorded', lambda path: path.write_text('overwrite'))
            self.assertEqual((Path(directory)/'unrecorded').read_text(), 'keep')

    def test_retry_after_producer_error(self):
        with tempfile.TemporaryDirectory() as directory:
            def fail(path):
                raise RuntimeError('interrupted before publication')
            with IngestRun(Path(directory), {}) as run:
                with self.assertRaises(RuntimeError):
                    run.artifact('test',fail)
            with IngestRun(Path(directory), {}) as run:
                run.artifact('test', lambda path: path.write_text('ok'))


if __name__ == '__main__':
    unittest.main()
