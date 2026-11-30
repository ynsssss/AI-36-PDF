import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pymupdf

from ai36_pdf.cli import main


def make_pdf(path: Path, pages: int = 2) -> None:
    document = pymupdf.open()
    for _ in range(pages):
        document.new_page(width=400, height=300)
    document.save(path)
    document.close()


LAYOUT = {
    "table_id": "works", "x_edges": [0, 100, 250], "y_edges": [0, 50],
    "columns": [{"key": "name", "type": "text"}, {"key": "quantity", "type": "decimal"}],
}


class LayoutFileTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def test_layout_file_reaches_the_extractor(self):
        source = self.root / "source.pdf"
        make_pdf(source)
        layout_path = self.root / "layouts.json"
        layout_path.write_text(json.dumps({"2": [LAYOUT]}), encoding="utf-8")
        captured = {}
        with patch("ai36_pdf.cli.extract_pdf") as extract:
            extract.return_value = {
                "document": {"path": "s.pdf", "sha256": "a" * 64, "page_count": 2},
                "pages": [{"page": 1}, {"page": 2}], "fact_groups": [],
                "review_issues": [], "schema_version": "1.0",
            }
            code = main(["extract", str(source), "--output", str(self.root / "o.json"),
                         "--table-layouts", str(layout_path)])
        self.assertEqual(code, 0)
        captured = extract.call_args.kwargs["config"].table_layouts
        self.assertEqual(captured, {2: (LAYOUT,)})

    def test_layout_file_must_be_a_page_keyed_object_of_grids(self):
        source = self.root / "source.pdf"
        make_pdf(source)
        # argparse turns a bad layout file into a usage error.
        for payload in ([LAYOUT], {"2": LAYOUT}, {"0": [LAYOUT]}):
            layout_path = self.root / "bad.json"
            layout_path.write_text(json.dumps(payload), encoding="utf-8")
            with self.subTest(payload=payload), self.assertRaises(SystemExit):
                main(["extract", str(source), "--output", str(self.root / "o2.json"),
                      "--table-layouts", str(layout_path)])

    def test_malformed_grid_inside_a_valid_file_is_rejected_before_render(self):
        source = self.root / "source.pdf"
        make_pdf(source)
        layout_path = self.root / "bad_grid.json"
        layout_path.write_text(json.dumps({"2": [{"table_id": "x"}]}), encoding="utf-8")
        output = self.root / "never.json"
        with self.assertRaisesRegex(ValueError, "x_edges"):
            main(["extract", str(source), "--output", str(output),
                  "--table-layouts", str(layout_path)])
        self.assertFalse(output.exists())

    def test_missing_layout_file_is_rejected_before_writing(self):
        source = self.root / "source.pdf"
        make_pdf(source)
        output = self.root / "never.json"
        with self.assertRaises(FileNotFoundError):
            main(["extract", str(source), "--output", str(output),
                  "--table-layouts", str(self.root / "absent.json")])
        self.assertFalse(output.exists())


if __name__ == '__main__':
    unittest.main()
