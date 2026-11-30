"""Header fields from the technical-and-economic characteristic (ТЭХ) table.

Real Chulpanovo page 24 carries a two-column table 'наименование →
показатель' inside OCR blocks, so the pair is read by geometry: the label sits
in the left column and its value in the right column on the same row band.

  'Вид строчтельства'            -> 'Строительство'
  'Центр питания'                -> 'Ф-03 ПС Чулпаново'
  'Уробень напряжения, кВ'       -> '10 kB'
  'Район по гололеду'            -> '3'
  'Район по бетру'               -> '2'

OCR corrupts the labels, so matching is on a normalized fold of the label with
the corrupt letters removed by their Cyrillic look-alikes. The value must sit to
the right of the label on the same band; a value above or below belongs to
another row and is not taken.

This is a second, independent source for the header. Where the assignment and
the ТЭХ both state a field, the ТЭХ wins: it describes the object being built,
while the assignment states the scope it was given (BR006/BR010).
"""

import re
import unicodedata
import unittest

from ai36_pdf.tep_header import extract_tep_header

# OCR blocks from 040620_1 (1).PDF page 24, geometry preserved.
BLOCKS = [
    {"text": "Технико-экономическая характеристика проектируемого объекта",
     "bbox_px": [321, 63, 1117, 90], "score": 0.99},
    {"text": "Показатель характеристики", "bbox_px": [795, 115, 1010, 140], "score": 0.99},
    {"text": "Наименование характеристики", "bbox_px": [230, 134, 480, 160], "score": 0.95},
    {"text": "B/-10KB", "bbox_px": [886, 148, 950, 172], "score": 0.88},
    {"text": "Вуд строчтельства", "bbox_px": [116, 186, 280, 212], "score": 0.84},
    {"text": "Строительство", "bbox_px": [856, 189, 990, 215], "score": 0.97},
    {"text": "Центр питания", "bbox_px": [119, 238, 250, 264], "score": 0.94},
    {"text": "Ф-03 ПС Чулпаново", "bbox_px": [828, 247, 990, 273], "score": 0.94},
    {"text": "Категория электроснабжения", "bbox_px": [125, 304, 340, 330], "score": 0.99},
    {"text": "10 kB", "bbox_px": [903, 337, 960, 363], "score": 0.83},
    {"text": "Уробень напряжения, кВ", "bbox_px": [119, 340, 330, 366], "score": 0.97},
    {"text": "3", "bbox_px": [917, 381, 930, 405], "score": 1.0},
    {"text": "Район по гололеду", "bbox_px": [119, 384, 275, 410], "score": 0.77},
    {"text": "2", "bbox_px": [917, 425, 930, 449], "score": 1.0},
    {"text": "Район по бетру", "bbox_px": [116, 419, 240, 445], "score": 0.71},
]


def header_from(blocks=None):
    return extract_tep_header(BLOCKS if blocks is None else blocks, page=24)


# OCR renders these Latin letters in place of Cyrillic ones.
_FOLD = {"A": "А", "B": "В", "C": "С", "E": "Е", "H": "Н", "K": "К",
         "M": "М", "O": "О", "P": "Р", "T": "Т", "X": "Х"}


def _fold(text):
    out = []
    for char in unicodedata.normalize("NFKC", str(text)):
        out.append(_FOLD.get(char, char))
    return " ".join("".join(out).split()).casefold()


class TepHeaderTests(unittest.TestCase):
    def test_construction_kind_is_read(self):
        entry = header_from()["project.construction_kind"]
        self.assertEqual(entry["value"], "Строительство")

    def test_supply_point_is_read_from_the_same_row(self):
        entry = header_from()["project.supply_point"]
        self.assertEqual(entry["value"], "Ф-03 ПС Чулпаново")

    def test_voltage_is_read_despite_the_corrupted_label(self):
        """'Уробень напряжения' is OCR for 'Уровень напряжения'."""
        entry = header_from()["project.voltage_level_kv"]
        self.assertEqual(entry["value"], "10")

    def test_correct_and_corrupted_voltage_labels_use_the_same_normalization(self):
        for label in ("Уровень напряжения, кВ", "Уровень напрядения, кВ", "Уробень напряжения, кВ"):
            with self.subTest(label=label):
                header = extract_tep_header([
                    {"text": label, "bbox_px": [100, 150, 250, 170]},
                    {"text": "10 кВ", "bbox_px": [500, 151, 560, 171]},
                ], page=24)
                self.assertIn("project.voltage_level_kv", header)
                self.assertEqual(header["project.voltage_level_kv"]["value"], "10")

    def test_voltage_carries_the_unit(self):
        self.assertEqual(header_from()["project.voltage_level_kv"]["unit"], "kV")

    def test_ice_and_wind_districts_are_read_as_separate_rows(self):
        header = header_from()
        self.assertEqual(header["project.ice_district"]["value"], "3")
        self.assertEqual(header["project.wind_district"]["value"], "2")

    def test_every_entry_records_page_and_bbox(self):
        for key, entry in header_from().items():
            with self.subTest(key=key):
                self.assertEqual(entry["page"], 24)
                self.assertEqual(entry["method"], "ocr")
                self.assertEqual(len(entry["bbox_px"]), 4)

    def test_a_label_without_a_right_hand_value_is_dropped(self):
        """'Категория электроснабжения' has no value on its row band."""
        self.assertNotIn("project.reliability_category", header_from())

    def test_blocks_outside_the_table_are_ignored(self):
        """The title row is not a data row."""
        header = header_from()
        self.assertNotIn("project.object_title", header)

    def test_empty_input_yields_nothing(self):
        self.assertEqual(extract_tep_header([], page=24), {})

    def test_no_table_text_yields_nothing(self):
        blocks = [{"text": "Просто абзац без таблицы", "bbox_px": [0, 0, 100, 20],
                   "score": 0.9}]
        self.assertEqual(extract_tep_header(blocks, page=24), {})


if __name__ == '__main__':
    unittest.main()