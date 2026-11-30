"""Public extraction controls for sparse frame-only native text."""
import json
import tempfile
import unittest
from pathlib import Path
import pymupdf
import pytest
from test_pdf_extract import FakeOCR
from ai36_pdf.pdf_extract import PDFExtractConfig, extract_pdf, _has_native_body_text

class SparseNativeFrameTests(unittest.TestCase):
    def test_frame_label_inside_body_geometry_does_not_hide_raster_body(self):
        """A lone 'Лист' footer label is frame text, not an outlined body read."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pdf_path = root / "frame_only.pdf"
            body = pymupdf.open()
            body_page = body.new_page(width=400, height=300)
            body_page.insert_text((20, 60), "Схема расположения оборудования",
                                  fontsize=12, fontname="china-s")
            image_path = root / "body.png"
            body_page.get_pixmap(dpi=150).save(image_path)
            body.close()

            doc = pymupdf.open()
            page = doc.new_page(width=595, height=842)
            page.insert_image(pymupdf.Rect(40, 80, 555, 740), filename=str(image_path))
            # Center of this bbox falls inside the legacy geometric body window.
            page.insert_text((280, 480), "Лист", fontsize=9, fontname="china-s")
            doc.save(pdf_path)
            doc.close()

            adapter = FakeOCR()
            settings = PDFExtractConfig(min_native_chars=0, checkpoint_dir=root / "cache")
            result = extract_pdf(pdf_path, render_dir=root / "renders",
                                 ocr_adapter=adapter, config=settings)

            self.assertEqual([call[1] for call in adapter.calls], [1])
            record = result["pages"][0]
            self.assertEqual(record["native_text"]["status"], "suspect")
            self.assertEqual(record["ocr"]["status"], "success")
            # Raw native evidence is preserved even though OCR ran.
            self.assertEqual(record["native_text"]["text"].strip(), "Лист")
            self.assertEqual([block["text"].strip() for block in
                              record["native_text"]["blocks"]], ["Лист"])
            self.assertEqual(record["ocr"]["blocks"][0]["text"],
                             "СИП-3 3x(1x70), L=0.043 км")
            manifest = json.loads((root / "cache" / "manifest.json").read_text())
            self.assertEqual(manifest["identity"]["native_body_policy"],
                             "marginal-text.v2")

    def test_engineering_text_mentioning_list_stays_usable(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = Path(tmp) / "body.pdf"
            doc = pymupdf.open()
            page = doc.new_page(width=400, height=300)
            page.insert_text(
                (30, 80),
                "Лист 12 содержит спецификацию оборудования и материалов.",
                fontsize=12,
                fontname="china-s",
            )
            doc.save(pdf_path)
            doc.close()

            adapter = FakeOCR()
            result = extract_pdf(pdf_path, render_dir=Path(tmp) / "renders",
                                 ocr_adapter=adapter)

            self.assertEqual(adapter.calls, [])
            self.assertEqual(result["pages"][0]["native_text"]["status"], "usable")
            self.assertEqual(result["pages"][0]["ocr"]["status"], "not_needed")
            self.assertIn("спецификацию", result["pages"][0]["native_text"]["text"])


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'artifacts/deliveries/batch5_20261103.v1/batch5_partial.v1/7161756/source.pdf'

@pytest.mark.skipif(not SOURCE.exists(), reason='optional original PDF not available')
def test_actual_frame_only_pages_and_native_body():
    with pymupdf.open(SOURCE) as doc:
        for page_number in (23, 25, 27):
            assert not _has_native_body_text(doc[page_number - 1])
        assert _has_native_body_text(doc[47])
