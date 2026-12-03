import tempfile
import unittest
from pathlib import Path

import pymupdf

from ai36_pdf.borders import (
    _inner_regions,
    _near_region,
    _overlaps_mostly,
    _recover_top_rows,
    _stamp_only,
    _table_bottom,
    detect_tables,
    sheet_stamp_text,
)


class FakePage:
    """The small part of a PyMuPDF page that the line sweep needs."""

    def __init__(self, width, height, horizontal, vertical, texts=()):
        self.rect = pymupdf.Rect(0, 0, width, height)
        items = [
            ("l", pymupdf.Point(x0, y), pymupdf.Point(x1, y))
            for x0, x1, y in horizontal
        ]
        items += [
            ("l", pymupdf.Point(x, y0), pymupdf.Point(x, y1))
            for y0, y1, x in vertical
        ]
        self._drawings = [{"items": items}]
        self._texts = [(pymupdf.Rect(box), text) for box, text in texts]

    def get_drawings(self):
        return self._drawings

    def get_text(self, kind, clip=None):
        return " ".join(
            text for box, text in self._texts if clip is None or box.intersects(clip)
        )


def sheet_with_table_and_stamp():
    """A ruled data table welded to the sheet frame, with a stamp below it."""
    horizontal = [(23, 581, 16), (23, 581, 829)]
    vertical = [(16, 829, 23), (16, 829, 581)]

    columns = [57, 230, 430, 581]
    rows = [61 + 25 * index for index in range(17)]  # 61..461
    for y in rows:
        horizontal.append((57, 581, y))
    for x in columns:
        vertical.append((61, 461, x))

    # The stamp shares the table's bottom rule; its own rules are shorter.
    for y in (486, 511):
        horizontal.append((57, 420, y))
    for x in (57, 180, 300, 420):
        vertical.append((461, 511, x))
    return FakePage(595, 842, horizontal, vertical)


class InnerRegionTests(unittest.TestCase):
    def test_shared_frame_and_stamp_leave_one_data_region(self):
        regions = _inner_regions(sheet_with_table_and_stamp())
        self.assertEqual(len(regions), 1)
        left, top, right, bottom = regions[0]
        self.assertAlmostEqual(left, 57, delta=1.0)
        self.assertAlmostEqual(top, 61, delta=1.0)
        self.assertAlmostEqual(right, 581, delta=1.0)
        self.assertAlmostEqual(bottom, 461, delta=1.0)

    def test_stacked_tables_separated_by_a_gap_stay_separate(self):
        horizontal = []
        vertical = []
        for top in (100, 300):
            for index in range(5):
                horizontal.append((57, 500, top + 25 * index))
            for x in (57, 200, 350, 500):
                vertical.append((top, top + 100, x))
        page = FakePage(595, 842, horizontal, vertical)
        regions = _inner_regions(page)
        self.assertEqual(
            [(round(top), round(bottom)) for _, top, _, bottom in regions],
            [(100, 200), (300, 400)],
        )


class TableBottomTests(unittest.TestCase):
    def test_stops_before_a_shorter_stamp_rule(self):
        horizontal = [(57, 581, 61), (57, 581, 86), (57, 581, 111), (57, 420, 136)]
        self.assertEqual(_table_bottom(horizontal, [61, 86, 111, 136], 57, 581), 111)

    def test_keeps_the_last_full_rule_when_the_next_is_short(self):
        horizontal = [(57, 581, 61), (168, 581, 86)]
        self.assertEqual(_table_bottom(horizontal, [61, 86], 57, 581), 61)


class StampTests(unittest.TestCase):
    STAMP = (
        "Инв. N° подл.\nПодп. и дата\nВзам. инв. N°\n"
        "Изм. Кол.уч. Лист N°док. Подпись Дата\n4"
    )

    def test_stamp_page_is_recognized(self):
        self.assertTrue(sheet_stamp_text(self.STAMP))

    def test_stamp_page_with_one_heading_is_recognized(self):
        self.assertTrue(sheet_stamp_text(self.STAMP + "\nСодержание"))

    def test_real_text_is_not_stamp(self):
        text = (
            "Ведомость объемов работ\n"
            "1. Установка опор СВ-95-3 - 14 шт.\n"
            "2. Монтаж провода СИП-2 3х70 - 0,115 км"
        )
        self.assertFalse(sheet_stamp_text(text))

    def test_page_sized_stamp_grid_is_not_a_table(self):
        page = FakePage(595, 842, horizontal=[], vertical=[])
        record = {
            "sheet_frame": False,
            "bbox_pt": [41, 42, 561, 798],
            "nonempty_cells": 3,
            "rows": [
                {"cells": [{"text": "Взам. инв. N°"}, {"text": ""}]},
                {"cells": [{"text": "Подп. и дата"}, {"text": ""}]},
                {"cells": [{"text": "Инв. N° подл."}, {"text": ""}]},
            ],
        }
        self.assertTrue(_stamp_only(record, page))

    def test_small_stamp_like_table_is_kept(self):
        page = FakePage(595, 842, horizontal=[], vertical=[])
        record = {
            "sheet_frame": False,
            "bbox_pt": [57, 600, 300, 780],
            "nonempty_cells": 3,
            "rows": [{"cells": [{"text": "Лист"}, {"text": ""}]}],
        }
        self.assertFalse(_stamp_only(record, page))


class NearRegionTests(unittest.TestCase):
    def test_table_trimmed_at_the_top_is_still_inside(self):
        region = (57.0, 672.0, 574.0, 828.0)
        trimmed = (57.0, 692.0, 574.0, 828.0)
        self.assertTrue(_near_region(trimmed, region))

    def test_table_outside_the_region_is_rejected(self):
        region = (57.0, 672.0, 574.0, 828.0)
        outside = (57.0, 660.0, 574.0, 828.0)
        self.assertFalse(_near_region(outside, region))


class RecoverTopRowTests(unittest.TestCase):
    def test_prepends_the_row_trimmed_by_the_finder(self):
        page = FakePage(
            595, 842,
            horizontal=[(57, 574, 672), (57, 574, 692)],
            vertical=[],
            texts=[
                ((60, 674, 160, 690), "Расстояние, м"),
                ((170, 674, 570, 690), "64"),
            ],
        )
        record = {
            "rows": [
                {
                    "bbox_pt": [57, 692, 574, 628],
                    "cells": [
                        {"bbox_pt": [57, 692, 167, 715], "text": "Номер опоры"},
                        {"bbox_pt": [167, 692, 574, 715], "text": "оп.4 оп.5"},
                    ],
                }
            ],
            "bbox_pt": [57, 692, 574, 715],
            "row_count": 1,
            "col_count": 2,
            "cell_count": 2,
            "nonempty_cells": 1,
            "plausible": False,
            "warnings": ["fewer than two non-empty cells"],
        }
        result = _recover_top_rows(page, record, (57.0, 672.0, 574.0, 828.0),
                                   [(57, 574, 672), (57, 574, 692)])
        self.assertEqual(result["row_count"], 2)
        self.assertEqual(result["rows"][0]["cells"][0]["text"], "Расстояние, м")
        self.assertEqual(result["rows"][0]["cells"][1]["text"], "64")
        self.assertEqual(result["bbox_pt"][1], 672.0)
        self.assertTrue(result["plausible"])


class OverlapTests(unittest.TestCase):
    def test_sub_run_is_dropped(self):
        outer = (57.0, 61.0, 581.0, 786.0)
        inner = (326.0, 426.0, 581.0, 829.0)
        self.assertTrue(_overlaps_mostly(outer, inner))

    def test_side_by_side_tables_are_not_duplicates(self):
        first = (57.0, 61.0, 300.0, 400.0)
        second = (320.0, 61.0, 581.0, 400.0)
        self.assertFalse(_overlaps_mostly(first, second))


class ParallelDetectionTests(unittest.TestCase):
    def test_parallel_and_serial_return_the_same_records(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'grid.pdf'
            document = pymupdf.open()
            for _ in range(4):
                page = document.new_page(width=400, height=300)
                x0, y0, width, height = 40, 40, 100, 25
                for row in range(5):
                    page.draw_line((x0, y0 + row * height),
                                   (x0 + 3 * width, y0 + row * height))
                for column in range(4):
                    page.draw_line((x0 + column * width, y0),
                                   (x0 + column * width, y0 + 4 * height))
                for row in range(4):
                    for column in range(3):
                        page.insert_text((x0 + column * width + 5,
                                          y0 + row * height + 16),
                                         f'r{row}c{column}', fontsize=8)
            document.save(path)
            document.close()
            self.assertEqual(detect_tables(path, workers=1),
                             detect_tables(path, workers=2))


if __name__ == "__main__":
    unittest.main()
