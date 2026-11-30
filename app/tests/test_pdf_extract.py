import tempfile
import json
from dataclasses import replace
import unittest
from pathlib import Path

import pymupdf

from ai36pipe.ocr.extract import PDFExtractConfig, extract_pdf
from ai36pipe.ocr.contracts import validate_extracted_document


class FakeOCR:
    def __init__(self):
        self.calls = []

    def recognize(self, image_path, *, page, config):
        self.calls.append((Path(image_path), page, dict(config)))
        return [
            {
                "text": "СИП-3 3x(1x70), L=0.043 км",
                "bbox_px": [10, 20, 240, 45],
                "score": 0.91,
            }
        ]


def make_pdf(path: Path) -> None:
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=300)
    page.insert_text((40, 80), "ТЭП\nПротяженность = 0,043 км", fontsize=14)
    doc.new_page(width=400, height=300)
    doc.save(path)
    doc.close()


class PDFExtractionTests(unittest.TestCase):
    def test_page_classification_is_embedded_and_recomputed_on_cached_ocr(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "classified.pdf"
            document = pymupdf.open()
            document.new_page(width=400, height=300)
            document.new_page(width=400, height=300)
            document.save(source)
            document.close()

            class ClassificationOCR(FakeOCR):
                def recognize(self, image_path, *, page, config):
                    self.calls.append((Path(image_path), page, dict(config)))
                    return [{"text": "Технико-экономическая характеристика",
                             "bbox_px": [10, 20, 240, 45], "score": .91}]

            adapter = ClassificationOCR()
            settings = PDFExtractConfig(ocr_pages=(2,),
                                        checkpoint_dir=root / "checkpoint")
            result = extract_pdf(source, ocr_adapter=adapter, config=settings,
                                 render_dir=root / "renders")
            assert not validate_extracted_document(result)

            ocr_labels = {item["label"]: item for item in
                          result["pages"][1]["classification"]}
            self.assertEqual(result["pages"][0]["classification"], [])
            self.assertIn("technical_economic", ocr_labels)
            self.assertEqual(ocr_labels["technical_economic"]["evidence"][0]["source"],
                             "ocr")
            self.assertEqual(ocr_labels["technical_economic"]["evidence"][0]["bbox_px"],
                             [10, 20, 240, 45])

            resumed = extract_pdf(source, ocr_adapter=adapter, config=settings,
                                  render_dir=root / "renders")
            self.assertEqual(resumed["pages"][1]["classification"],
                             result["pages"][1]["classification"])
            self.assertEqual(len(adapter.calls), 1)
            checkpoint = json.loads((root / "checkpoint" / "manifest.json").read_text())
            self.assertNotIn("classification", checkpoint["pages"]["2"]["evidence"])

    def test_explicit_page_layout_reconstructs_ocr_tokens_for_review_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_pdf(root / "source.pdf")
            layout = {"table_id": "works", "x_edges": [0, 100, 250],
                      "y_edges": [0, 50], "columns": [
                          {"key": "name", "type": "text"},
                          {"key": "quantity", "type": "decimal"}]}
            class TableOCR(FakeOCR):
                def recognize(self, image_path, *, page, config):
                    super().recognize(image_path, page=page, config=config)
                    return [
                        {"text": "40", "bbox_px": [160, 10, 180, 25], "score": .91},
                        {"text": "Подвес", "bbox_px": [10, 10, 70, 25], "score": .93},
                    ]
            settings = PDFExtractConfig(ocr_pages=(2,), table_layouts={2: (layout,)},
                                        checkpoint_dir=root / "checkpoint")
            adapter = TableOCR()
            result = extract_pdf(root / "source.pdf", config=settings, ocr_adapter=adapter,
                                 render_dir=root / "renders")
            assert not validate_extracted_document(result)
            self.assertEqual(result["pages"][0]["tables"], [])
            table = result["pages"][1]["tables"][0]
            self.assertEqual(table["logical_rows"][0]["values"],
                             {"name": "Подвес", "quantity": "40"})
            self.assertEqual(table["raw_cells"][0]["block_indices"], [1])
            self.assertEqual(table["status"], "review_required")
            self.assertEqual(result["fact_groups"], [])
            self.assertTrue(any(issue["code"] == "TABLE_REVIEW_REQUIRED"
                                for issue in result["review_issues"]))
            resumed = extract_pdf(root / "source.pdf", config=settings, ocr_adapter=adapter,
                                  render_dir=root / "renders")
            self.assertEqual(resumed["pages"][1]["tables"], result["pages"][1]["tables"])
            self.assertEqual(len(adapter.calls), 1)

    def test_table_layout_cannot_reuse_checkpoint_with_different_grid(self):
        """A grid change must reuse cached OCR instead of re-running it.

        OCR blocks do not depend on the grid, so the layout is not part of the
        checkpoint identity and table rows are recomputed on every run.
        """
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_pdf(root / "source.pdf")
            layout = {"table_id": "works", "x_edges": [0, 100, 250],
                      "y_edges": [0, 50], "columns": [
                          {"key": "name", "type": "text"},
                          {"key": "quantity", "type": "decimal"}]}

            class TableOCR(FakeOCR):
                def recognize(self, image_path, *, page, config):
                    super().recognize(image_path, page=page, config=config)
                    return [
                        {"text": "40", "bbox_px": [160, 10, 180, 25], "score": .91},
                        {"text": "Подвес", "bbox_px": [10, 10, 70, 25], "score": .93},
                    ]

            settings = PDFExtractConfig(ocr_pages=(2,), table_layouts={2: (layout,)},
                                        checkpoint_dir=root / "checkpoint")
            adapter = TableOCR()
            extract_pdf(root / "source.pdf", config=settings, ocr_adapter=adapter,
                        render_dir=root / "renders")
            self.assertEqual(len(adapter.calls), 1)

            changed = {**layout, "x_edges": [0, 120, 250]}
            rerun = extract_pdf(root / "source.pdf", config=replace(
                settings, table_layouts={2: (changed,)}), ocr_adapter=adapter,
                render_dir=root / "renders")
            self.assertEqual(len(adapter.calls), 1, "OCR must not re-run for a grid change")
            self.assertEqual(rerun["pages"][1]["tables"][0]["logical_rows"][0]["values"],
                             {"name": "Подвес", "quantity": "40"})

    def test_invalid_table_layout_rejects_before_render_and_no_ocr_stays_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_pdf(root / "source.pdf")
            layout = {"table_id": "works", "x_edges": [0, 100],
                      "y_edges": [0, 50], "columns": [{"key": "name", "type": "text"}]}
            for table_layouts in ({3: (layout,)}, {2: ({**layout, "x_edges": [0, 0]},)}):
                with self.subTest(table_layouts=table_layouts), self.assertRaises(ValueError):
                    extract_pdf(root / "source.pdf", config=PDFExtractConfig(
                        table_layouts=table_layouts), render_dir=root / "renders")
                self.assertFalse((root / "renders").exists())
            result = extract_pdf(root / "source.pdf", config=PDFExtractConfig(
                table_layouts={2: (layout,)}))
            self.assertEqual(result["pages"][1]["tables"], [])
            self.assertTrue(any(issue["code"] == "TABLE_OCR_REQUIRED"
                                for issue in result["review_issues"]))

    def test_invalid_limits_and_page_numbers_reject_before_render(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_pdf(root / "source.pdf")
            for changes in ({"ocr_pages": (0,)}, {"ocr_pages": (3,)}, {"ocr_pages": (True,)},
                            {"ocr_pages": (1.5,)}, {"max_pages": 0}, {"max_pixels": 0},
                            {"render_dpi": 1.5}, {"min_native_chars": -1}):
                with self.subTest(changes=changes), self.assertRaises(ValueError):
                    extract_pdf(root / "source.pdf", ocr_adapter=FakeOCR(),
                                config=PDFExtractConfig(**changes), render_dir=root / "renders")
            self.assertFalse((root / "renders").exists())

    def test_checkpoint_rejects_changed_source_configuration_or_corrupt_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "source.pdf"
            make_pdf(source)
            settings = PDFExtractConfig(ocr_pages=(2,), checkpoint_dir=root / "cache")
            adapter = FakeOCR()
            extract_pdf(source, ocr_adapter=adapter, config=settings, render_dir=root / "renders")
            manifest_path = root / "cache" / "manifest.json"
            original = manifest_path.read_bytes()
            for changes in ({"ocr_pages": (1,)}, {"render_dpi": 120},
                            {"ocr_config": {"lang": "en"}}, {"min_native_chars": 30},
                            {"max_pixels": 1234}, {"max_pages": 2}):
                with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, "checkpoint.*mismatch"):
                    extract_pdf(source, ocr_adapter=adapter, config=replace(settings, **changes),
                                render_dir=root / "renders")
                self.assertEqual(manifest_path.read_bytes(), original)
            make_pdf(root / "different.pdf")
            with self.assertRaisesRegex(ValueError, "checkpoint.*mismatch"):
                extract_pdf(root / "different.pdf", ocr_adapter=adapter, config=settings,
                            render_dir=root / "renders")
            corrupted = json.loads(original)
            corrupted["pages"]["2"]["evidence"]["ocr"]["blocks"][0]["text"] = "tampered"
            manifest_path.write_text(json.dumps(corrupted))
            with self.assertRaisesRegex(ValueError, "checkpoint.*integrity"):
                extract_pdf(source, ocr_adapter=adapter, config=settings, render_dir=root / "renders")
            self.assertEqual(len(adapter.calls), 1)

    def test_checkpoint_resumes_success_and_retries_failed_page(self):
        """Fake adapter tests durable evidence, not OCR quality."""
        class FailingOnceOCR(FakeOCR):
            def recognize(self, image_path, *, page, config):
                blocks = super().recognize(image_path, page=page, config=config)
                if page == 3 and len(self.calls) == 2:
                    raise RuntimeError("fake transient failure")
                return blocks

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_pdf(root / "source.pdf")
            with pymupdf.open(root / "source.pdf") as doc:
                doc.new_page(width=400, height=300)
                doc.save(root / "three.pdf")
            settings = PDFExtractConfig(ocr_pages=(2, 3), checkpoint_dir=root / "cache")
            adapter = FailingOnceOCR()
            first = extract_pdf(root / "three.pdf", ocr_adapter=adapter, config=settings,
                                render_dir=root / "renders")
            image = Path(first["pages"][1]["render"]["path"])
            mtime = image.stat().st_mtime_ns
            manifest = json.loads((root / "cache" / "manifest.json").read_text())
            self.assertEqual(manifest["pages"]["2"]["status"], "success")
            self.assertEqual(manifest["pages"]["3"]["status"], "error")
            first["pages"][1]["ocr"]["blocks"][0]["text"] = "caller mutation"
            second = extract_pdf(root / "three.pdf", ocr_adapter=adapter, config=settings,
                                 render_dir=root / "renders")
            self.assertEqual([call[1] for call in adapter.calls], [2, 3, 3])
            self.assertEqual(image.stat().st_mtime_ns, mtime)
            self.assertNotEqual(second["pages"][1]["ocr"]["blocks"][0]["text"], "caller mutation")
            self.assertEqual(second["pages"][2]["ocr"]["status"], "success")
            extract_pdf(root / "three.pdf", ocr_adapter=adapter, config=settings,
                        render_dir=root / "renders")
            self.assertEqual(len(adapter.calls), 3)

    def test_page_and_pixel_limits_skip_without_rendering(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            doc = pymupdf.open()
            for _ in range(3):
                doc.new_page(width=400, height=300)
            doc.save(root / "blank.pdf")
            doc.close()
            for limits, expected_calls in [({"max_pages": 1}, [1]), ({"max_pixels": 10}, [])]:
                with self.subTest(limits=limits):
                    adapter = FakeOCR()
                    result = extract_pdf(root / "blank.pdf", render_dir=root / str(len(expected_calls)),
                                         ocr_adapter=adapter,
                                         config=PDFExtractConfig(ocr_pages=(1, 2, 3), **limits))
                    self.assertEqual([c[1] for c in adapter.calls], expected_calls)
                    for page in result["pages"][len(expected_calls):]:
                        self.assertEqual(page["ocr"]["status"], "skipped")
                        self.assertIsNone(page["render"]["path"])
                    self.assertTrue(result["review_issues"])

    def test_explicit_selection_renders_only_needed_selected_pages(self):
        """Fake OCR proves routing only, not Paddle quality."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "source.pdf"
            make_pdf(source)
            with pymupdf.open(source) as doc:
                doc.new_page(width=400, height=300)
                doc.save(root / "three.pdf")
            adapter = FakeOCR()
            result = extract_pdf(root / "three.pdf", render_dir=root / "renders",
                                 ocr_adapter=adapter,
                                 config=PDFExtractConfig(ocr_pages=(1, 3)))
            self.assertEqual(len(result["pages"]), 3)
            self.assertEqual([call[1] for call in adapter.calls], [3])
            self.assertIsNone(result["pages"][0]["render"]["path"])
            self.assertIsNone(result["pages"][1]["render"]["path"])
            self.assertEqual(result["pages"][1]["ocr"]["status"], "skipped")
            self.assertEqual(result["review_issues"][0]["code"], "OCR_REQUIRED")
            self.assertEqual(len(list((root / "renders").glob("*.png"))), 1)

    def test_native_pages_are_kept_and_empty_page_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pdf_path = root / "source.pdf"
            render_dir = root / "renders"
            make_pdf(pdf_path)

            result = extract_pdf(
                pdf_path,
                render_dir=render_dir,
                config=PDFExtractConfig(render_dpi=150),
            )

            self.assertEqual(result["document"]["page_count"], 2)
            self.assertEqual(len(result["pages"]), 2)
            self.assertEqual(result["pages"][0]["native_text"]["status"], "usable")
            self.assertEqual(result["pages"][0]["ocr"]["status"], "not_needed")
            self.assertEqual(result["pages"][1]["native_text"]["status"], "empty")
            self.assertEqual(result["pages"][1]["ocr"]["status"], "error")
            self.assertTrue(result["review_issues"])
            self.assertTrue((render_dir / "page_0001_150dpi.png").is_file())
            self.assertTrue((render_dir / "page_0002_150dpi.png").is_file())

    def test_ocr_adapter_runs_only_for_pages_that_need_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pdf_path = root / "source.pdf"
            render_dir = root / "renders"
            make_pdf(pdf_path)
            adapter = FakeOCR()

            result = extract_pdf(
                pdf_path,
                render_dir=render_dir,
                ocr_adapter=adapter,
                config=PDFExtractConfig(render_dpi=300, ocr_config={"limit": 640}),
            )

            self.assertEqual([call[1] for call in adapter.calls], [2])
            self.assertEqual(result["pages"][1]["ocr"]["status"], "success")
            self.assertEqual(result["pages"][1]["ocr"]["blocks"][0]["text"], "СИП-3 3x(1x70), L=0.043 км")
            self.assertEqual(result["pages"][1]["ocr"]["blocks"][0]["bbox_px"], [10, 20, 240, 45])
            self.assertEqual(result["pages"][1]["render"]["dpi"], 300)
            self.assertFalse(result["review_issues"])

    def test_native_quality_gate_marks_garbled_text_suspect(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = Path(tmp) / "garbled.pdf"
            doc = pymupdf.open()
            page = doc.new_page(width=400, height=300)
            page.insert_text((30, 80), "€оюз ^енстве", fontsize=14)
            doc.save(pdf_path)
            doc.close()

            result = extract_pdf(pdf_path)

            self.assertEqual(result["pages"][0]["native_text"]["status"], "suspect")
            self.assertEqual(result["pages"][0]["ocr"]["status"], "error")


if __name__ == "__main__":
    unittest.main()
