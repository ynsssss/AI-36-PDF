"""Resource supervision uses real lightweight children, never Paddle models."""
import sys
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch


class OCRRuntimeTests(unittest.TestCase):
    def test_fake_paddle_boundary_runs_in_child_with_effective_config_and_metadata(self):
        """Fake module exercises IPC only; not real model accuracy."""
        from ai36_pdf.pdf_extract import GuardedPaddleOCRAdapter, PaddleOCRAdapter
        self.assertIs(PaddleOCRAdapter, GuardedPaddleOCRAdapter)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "paddleocr.py").write_text('''
import os
__version__ = "fake-3.test"
class PaddleOCR:
    def __init__(self, **settings):
        self.settings = settings
        self._params = {"text_detection_model_name": "fake-det", "text_recognition_model_name": "fake-rec"}
    def predict(self, path):
        assert self.settings["text_det_limit_side_len"] == 320
        class Result:
            json = {"res": {"rec_texts": [str(os.getpid())], "rec_scores": [0.9], "rec_boxes": [[1,2,3,4]]}}
        return [Result()]
''', encoding="utf-8")
            image = root / "page.png"
            image.write_bytes(b"fake image")
            before = sys.modules.get("paddleocr")
            adapter = GuardedPaddleOCRAdapter(config={"text_det_limit_side_len": 320})
            self.assertIs(sys.modules.get("paddleocr"), before)
            with patch.dict(os.environ, {"PYTHONPATH": str(root)}):
                blocks = adapter.recognize(image, page=1, config=adapter.config)
            self.assertNotEqual(int(blocks[0]["text"]), os.getpid())
            self.assertEqual(adapter.last_metadata["versions"]["paddleocr"], "fake-3.test")
            self.assertEqual(adapter.last_metadata["models"]["text_recognition_model_name"], "fake-rec")
            self.assertEqual(adapter.config["text_det_limit_side_len"], 320)
            self.assertIs(sys.modules.get("paddleocr"), before)

    def test_memory_guard_kills_real_child_and_disk_guard_prevents_launch(self):
        from ai36_pdf.ocr_runtime import OCRResourceError, run_guarded
        import psutil
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaisesRegex(OCRResourceError, "memory") as caught:
                run_guarded([sys.executable, "-c", "import time; x=bytearray(20_000_000); time.sleep(60)"],
                            work_dir=root, memory_limit_bytes=1, timeout_seconds=3)
            self.assertFalse(psutil.pid_exists(caught.exception.pid))
            with self.assertRaisesRegex(OCRResourceError, "disk") as caught:
                run_guarded([sys.executable, "-c", "open('launched', 'w').close()"],
                            work_dir=root, min_free_disk_bytes=10**30)
            self.assertIsNone(caught.exception.pid)
            self.assertFalse((root / "launched").exists())

    def test_timeout_kills_a_real_hung_child(self):
        from ai36_pdf.ocr_runtime import OCRResourceError, run_guarded
        import psutil
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            started = time.monotonic()
            with self.assertRaisesRegex(OCRResourceError, "timeout") as caught:
                run_guarded([sys.executable, "-c", "import time; time.sleep(60)"],
                            work_dir=root, timeout_seconds=0.2)
            self.assertLess(time.monotonic() - started, 3)
            self.assertFalse(psutil.pid_exists(caught.exception.pid))


if __name__ == "__main__":
    unittest.main()
