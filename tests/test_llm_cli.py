import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from openpyxl import Workbook

from ai36_pdf.cli import main


class LlmCliTests(unittest.TestCase):
    def _write_extracted(self, path, text="Support 108"):
        extracted = {
            "schema_version": "1.0",
            "document": {"path": "fixture.pdf", "sha256": "d" * 64,
                         "page_count": 1},
            "pages": [{"page": 1, "native_text": {
                "status": "usable" if text else "empty", "text": text,
                "blocks": [{"text": text}] if text else [],
            }}],
            "fact_groups": [], "review_issues": [],
        }
        path.write_text(json.dumps(extracted), encoding="utf-8")

    def test_llm_suggest_posts_only_evidence_and_writes_review_artifact(self):
        model_result = {
            "suggestions": [{
                "kind": "support", "field_key": "support.number",
                "raw_value": "108", "unit": None,
                "rationale": "Read directly from the text.",
                "uncertainty": "low",
                "evidence_refs": ["p1:native_text:0"],
            }],
            "unresolved_questions": [],
        }
        response = {"choices": [{"message": {"content": json.dumps(model_result)}}]}
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "extracted.json"
            output = Path(directory) / "suggestions.json"
            self._write_extracted(source)
            with (
                patch.dict(os.environ, {
                    "OPENROUTER_API_KEY": "test-only-key",
                    "PYTHON_DOTENV_DISABLED": "1",
                }, clear=True),
                patch("ai36_pdf.openrouter.urlopen") as urlopen_mock,
            ):
                urlopen_mock.return_value.__enter__.return_value.read.return_value = (
                    json.dumps(response).encode("utf-8")
                )
                output_text = io.StringIO()
                with redirect_stdout(output_text):
                    self.assertEqual(main([
                        "llm-suggest", str(source), "--output", str(output),
                    ]), 0)
            artifact = json.loads(output.read_text("utf-8"))
            self.assertEqual(artifact["status"], "review_required")
            self.assertEqual(artifact["source_document_sha256"], "d" * 64)
            self.assertEqual(artifact["suggestions"][0]["evidence_refs"],
                             ["p1:native_text:0"])
            request = urlopen_mock.call_args.args[0]
            payload = json.loads(request.data.decode("utf-8"))
            self.assertEqual(payload["model"], "z-ai/glm-5.3-flash")
            self.assertEqual(request.full_url,
                             "https://openrouter.ai/api/v1/chat/completions")
            self.assertEqual(request.get_header("Authorization"),
                             "Bearer test-only-key")
            self.assertIn("Support 108", payload["messages"][1]["content"])
            self.assertNotIn("fixture.pdf", payload["messages"][1]["content"])
            self.assertNotIn("test-only-key", output_text.getvalue())

    def test_invalid_input_fails_before_client_or_transport(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "invalid.json"
            output = Path(directory) / "suggestions.json"
            source.write_text("{}", encoding="utf-8")
            with (
                patch.dict(os.environ, {
                    "OPENROUTER_API_KEY": "test-only-key",
                    "PYTHON_DOTENV_DISABLED": "1",
                }, clear=True),
                patch("ai36_pdf.openrouter.OpenRouterClient") as client_class,
                patch("ai36_pdf.openrouter.urlopen") as urlopen_mock,
                self.assertRaises(ValueError),
            ):
                main(["llm-suggest", str(source), "--output", str(output)])
            client_class.assert_not_called()
            urlopen_mock.assert_not_called()
            self.assertFalse(output.exists())

    def test_existing_output_is_preserved_and_no_request_is_sent(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "extracted.json"
            output = Path(directory) / "suggestions.json"
            self._write_extracted(source)
            output.write_text("keep this", encoding="utf-8")
            with (
                patch.dict(os.environ, {"PYTHON_DOTENV_DISABLED": "1"}, clear=True),
                patch("ai36_pdf.openrouter.urlopen") as urlopen_mock,
                self.assertRaisesRegex(ValueError, "output already exists"),
            ):
                main(["llm-suggest", str(source), "--output", str(output)])
            self.assertEqual(output.read_text("utf-8"), "keep this")
            urlopen_mock.assert_not_called()

    def test_resolve_and_export_do_not_invoke_openrouter(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            extracted = root / "extracted.json"
            facts = root / "facts.json"
            source_workbook = root / "source.xlsx"
            blank_workbook = root / "blank.xlsx"
            profile = root / "profile.json"
            bindings = root / "bindings.json"
            output = root / "filled.xlsx"
            self._write_extracted(extracted)
            workbook = Workbook()
            workbook.worksheets[0]["A1"] = "Header"
            workbook.save(source_workbook)
            workbook.close()
            bindings.write_text(json.dumps({"bindings": []}), encoding="utf-8")
            with (
                patch.dict(os.environ, {
                    "OPENROUTER_API_KEY": "test-only-key",
                    "PYTHON_DOTENV_DISABLED": "1",
                }, clear=True),
                patch("ai36_pdf.openrouter.OpenRouterClient") as client_class,
                patch("ai36_pdf.openrouter.urlopen") as urlopen_mock,
                redirect_stdout(io.StringIO()),
            ):
                self.assertEqual(main([
                    "resolve", str(extracted), "--output", str(facts),
                ]), 0)
                self.assertEqual(main([
                    "template-profile", str(source_workbook),
                    "--blank", str(blank_workbook), "--output", str(profile),
                ]), 0)
                self.assertEqual(main([
                    "export", str(facts), "--profile", str(profile),
                    "--template", str(blank_workbook), "--bindings", str(bindings),
                    "--output", str(output),
                ]), 0)
            client_class.assert_not_called()
            urlopen_mock.assert_not_called()
