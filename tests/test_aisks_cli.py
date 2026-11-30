import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ai36_pdf.cli import build_parser, main
from ai36_pdf.metadata import load_project_metadata

ROWS = [{"object_id":"10", "object_code":"TEST", "pd_id":"20", "pd_number":"PD-1", "pd_name":"Test document", "file_id":"30", "file_name":"drawing.pdf", "file_extension":".pdf", "plan_comissioning_date":"2026-10-01"}]


class Client:
    downloads = 0
    logins = 0
    def __init__(self, **kwargs):
        pass
    def login(self, login, password):
        Client.logins += 1
    def download_main(self, pd_id, destination):
        import pymupdf
        Client.downloads += 1
        with pymupdf.open() as document:
            page = document.new_page()
            page.insert_text((72,72),'Example project document with usable native text.')
            document.save(destination)


class CLITests(unittest.TestCase):
    def test_parser_scoped_command(self):
        args = build_parser().parse_args(['aisks-ingest','--object-code','TEST','--output','out'])
        self.assertEqual(args.object_code,'TEST')
        self.assertEqual(args.ocr,'none')
        self.assertFalse(args.insecure)

    def test_missing_config_has_sanitized_diagnostic(self):
        with patch.dict(os.environ,{},clear=True), tempfile.TemporaryDirectory() as directory:
            output = io.StringIO()
            with contextlib.redirect_stderr(output):
                code = main(['aisks-ingest','--object-code','TEST','--output',directory,'--env-file',str(Path(directory)/'absent')])
            self.assertEqual(code,1)
            self.assertIn('AISKS_DB_DSN',output.getvalue())

    def test_invalid_base_url_is_rejected_before_manifest_can_store_credentials(self):
        env={'AISKS_DB_DSN':'test-dsn','AISKS_LOGIN':'test','AISKS_PASSWORD':'test',
             'AISKS_BASE_URL':'https://user:URL_SECRET@aisks.netcom.corp'}
        with patch.dict(os.environ,env,clear=True), tempfile.TemporaryDirectory() as directory:
            output=io.StringIO()
            with patch('ai36_pdf.aisks_db.fetch_documents',return_value=ROWS), contextlib.redirect_stderr(output):
                code=main(['aisks-ingest','--object-code','TEST','--output',directory,
                           '--env-file',str(Path(directory)/'absent')])
            self.assertEqual(code,1)
            self.assertFalse((Path(directory)/'ingest_manifest.json').exists())
            self.assertNotIn('URL_SECRET',output.getvalue())

    def test_database_to_pdf_metadata_extract_facts_and_resume(self):
        self.assertIn('aisks-ingest', build_parser().format_help())
        env={'AISKS_DB_DSN':'not-a-real-dsn','AISKS_LOGIN':'SECRET_LOGIN','AISKS_PASSWORD':'SECRET_PASSWORD'}
        Client.downloads=Client.logins=0
        with patch.dict(os.environ,env,clear=True), tempfile.TemporaryDirectory() as directory:
            args=['aisks-ingest','--object-code','TEST','--output',directory,'--env-file',str(Path(directory)/'absent')]
            stdout = io.StringIO()
            with patch('ai36_pdf.aisks_db.fetch_documents',return_value=ROWS), patch('ai36_pdf.aisks.AISClient',Client), contextlib.redirect_stdout(stdout):
                self.assertEqual(main(args),0)
                self.assertEqual(main(args),0)
            self.assertEqual(Client.downloads,1)
            self.assertEqual(Client.logins,1)
            root=Path(directory)
            facts=json.loads((root/'structured_facts.json').read_text())
            extracted=json.loads((root/'extracted_document.json').read_text())
            metadata=load_project_metadata(root/'project_metadata.json',expected_document_sha256=extracted['document']['sha256'])
            self.assertEqual(metadata['pd_id'],'20')
            self.assertTrue(any(f['field_key']=='commissioning.date' for f in facts['facts']))
            for path in root.glob('*.json'):
                self.assertNotIn('SECRET_',path.read_text())
                self.assertNotIn('not-a-real-dsn',path.read_text())
            self.assertNotIn('SECRET_',stdout.getvalue())


if __name__=='__main__':
    unittest.main()
