import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pymupdf

from ai36_pdf.cli import main


def make_pdf(path: Path, pages: int = 3) -> None:
    document = pymupdf.open()
    for _ in range(pages):
        document.new_page(width=400, height=300)
    document.save(path)
    document.close()


class ExtractBoundingTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def _run(self, extra, pdf_pages=3, expect=0):
        source = self.root / "source.pdf"
        make_pdf(source, pdf_pages)
        output = self.root / "extracted.json"
        captured = {}

        class Recorder:
            def __init__(self):
                self.calls = []

            def recognize(self, image_path, *, page, config):
                self.calls.append(page)
                return [{"text": "40 м", "bbox_px": [10, 10, 60, 25], "score": .9}]

        recorder = Recorder()
        with patch("ai36_pdf.cli.PaddleOCRAdapter", return_value=recorder):
            with patch("ai36_pdf.cli.extract_pdf") as extract:
                extract.return_value = {
                    "document": {"path": "source.pdf", "sha256": "a" * 64, "page_count": pdf_pages},
                    "pages": [{"page": index} for index in range(1, pdf_pages + 1)],
                    "fact_groups": [],
                    "review_issues": [],
                    "schema_version": "1.0",
                }
                code = main(["extract", str(source), "--output", str(output), *extra])
                captured["config"] = extract.call_args.kwargs["config"]
                captured["adapter"] = extract.call_args.kwargs["ocr_adapter"]
        self.assertEqual(code, expect)
        return captured, recorder

    def test_ocr_pages_and_max_pages_reach_the_extractor(self):
        captured, _ = self._run(
            ["--ocr", "paddle", "--ocr-pages", "1,3", "--max-pages", "2",
             "--checkpoint-dir", str(self.root / "cache")]
        )
        config = captured["config"]
        self.assertEqual(config.ocr_pages, (1, 3))
        self.assertEqual(config.max_pages, 2)
        self.assertEqual(config.checkpoint_dir, str(self.root / "cache"))

    def test_ocr_pages_accepts_spaces_and_rejects_bad_values(self):
        captured, _ = self._run(["--ocr", "paddle", "--ocr-pages", "1, 3"])
        self.assertEqual(captured["config"].ocr_pages, (1, 3))
        for bad in ("0", "-1", "1.5", "abc", "1,,3", ""):
            with self.subTest(bad=bad), self.assertRaises(SystemExit):
                self._run(["--ocr", "paddle", "--ocr-pages", bad])

    def test_bounded_selection_limits_ocr_calls_on_a_real_document(self):
        """A bounded run must not touch pages the caller excluded.

        These pages have no native text, so a selected page reports OCR
        required (`error`) while an excluded one is `skipped`.
        """
        source = self.root / "blank.pdf"
        make_pdf(source, 3)
        output = self.root / "bounded.json"
        code = main([
            "extract", str(source), "--output", str(output),
            "--render-dir", str(self.root / "renders"),
            "--ocr", "none", "--ocr-pages", "1,3",
        ])
        self.assertEqual(code, 0)
        payload = json.loads(output.read_text("utf-8"))
        self.assertEqual(payload["document"]["page_count"], 3)
        self.assertEqual([page["ocr"]["status"] for page in payload["pages"]],
                         ["error", "skipped", "error"])
        self.assertEqual([page["native_text"]["status"] for page in payload["pages"]],
                         ["empty", "empty", "empty"])
        self.assertTrue(all(issue["code"] == "OCR_REQUIRED"
                            for issue in payload["review_issues"]))
        self.assertEqual([issue["page"] for issue in payload["review_issues"]], [1, 2, 3])

    def test_limits_and_render_budget_are_validated(self):
        for flag, value in (("--max-pages", "0"), ("--max-pixels", "0"),
                            ("--render-dpi", "0")):
            with self.subTest(flag=flag), self.assertRaises(SystemExit):
                self._run(["--ocr", "paddle", flag, value])


if __name__ == '__main__':
    unittest.main()
