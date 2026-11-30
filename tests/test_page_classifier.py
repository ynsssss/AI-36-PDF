"""Evidence-based page labels from native text and available OCR blocks.

The delivered PDFs have no reliable page order: Chulpanovo has 47 pages with
one outline entry, Havan 33 with none. Labels help route/review pages but do not
start OCR or select new scan pages; scans without OCR evidence stay unlabelled.

Multi-label is intentional: a sheet may carry both a table and a drawing. Real
example: Chulpanovo 22 combines a strip-of-earth title with a ТЭП table.

Classification never infers a page role from its number. An unlabelled page is
honest; a guessed one is not (BR005: section placement is not fixed).
"""

import unittest

from ai36_pdf.page_classifier import classify_pages, classify_page


def labels_by_name(labels):
    return {item["label"]: item for item in labels}

# Verbatim OCR strings from the delivered PDFs.

CHULP_22 = [  # РАЗДЕЛ 2. Проект полосы отвода + ТЭП indicators table
    {"text": "РАЗДЕЛ 2. Проект полосы отвода", "bbox_px": [512, 47, 800, 70]},
    {"text": "Показатель", "bbox_px": [1047, 806, 1150, 830]},
    {"text": "Наименование и техническая характеристика", "bbox_px": [319, 822, 700, 846]},
    {"text": "Протяженность объекта (строительная длина ВЛ-10 кВ)", "bbox_px": [194, 861, 700, 885]},
    {"text": "43", "bbox_px": [1097, 861, 1120, 885]},
    {"text": "Ед. u3м", "bbox_px": [928, 817, 980, 841]},
]

CHULP_24 = [  # Технико-экономическая характеристика
    {"text": "Технико-экономическая характеристика проектируемого объекта",
     "bbox_px": [321, 63, 1117, 90]},
    {"text": "Наименование характеристики", "bbox_px": [230, 134, 480, 160]},
    {"text": "Показатель характеристики", "bbox_px": [795, 115, 1010, 140]},
    {"text": "Центр питания", "bbox_px": [119, 238, 250, 264]},
]

CHULP_36 = [  # Заземление опор — a grounding scheme, not a table
    {"text": "Заземление опор Вл-10кВ", "bbox_px": [880, 74, 1100, 98]},
    {"text": "заземляющий", "bbox_px": [1403, 415, 1500, 439]},
    {"text": "проводни", "bbox_px": [771, 435, 850, 459]},
    {"text": "На опорах ВЛ-10кВ выполнить заземляющие устройства",
     "bbox_px": [225, 1276, 700, 1300]},
]

HAVAN_27 = [  # Таблица 1 - Спецификация
    {"text": "Таблица 1 - Спецификация", "bbox_px": [1200, 700, 1400, 730]},
    {"text": "В таблице 1 даны материалы для стойки СВ 95",
     "bbox_px": [147, 1587, 675, 1614]},
    {"text": "Наименование", "bbox_px": [100, 900, 250, 930]},
    {"text": "Обозначение", "bbox_px": [700, 900, 850, 930]},
    {"text": "Поз", "bbox_px": [100, 870, 150, 900]},
]

HAVAN_24 = [
    {"text": "Размерные данные приме", "bbox_px": [1734, 842, 1780, 870]},
    {"text": "енительно к опоре П11 на стойке СВ-110-5.",
     "bbox_px": [1989, 842, 2428, 870]},
    {"text": "Спецификация изделий", "bbox_px": [1648, 897, 1893, 936]},
    {"text": "Комплект промежуточной подвески ES 1500 1000 даН ПСК",
     "bbox_px": [1206, 1026, 1799, 1066]},
]

HAVAN_26 = [
    {"text": "Спецификация материалов заземления опор ВЛ-0,4кВ",
     "bbox_px": [396, 58, 930, 85]},
    {"text": "промежуточная опора", "bbox_px": [235, 565, 423, 584]},
    {"text": "анкерная опора", "bbox_px": [855, 562, 991, 581]},
    {"text": "Круг Ф16, ГОСТ 2590-86", "bbox_px": [208, 263, 443, 291]},
    {"text": "Кол. на 1ст. оп.", "bbox_px": [891, 134, 938, 239]},
    {"text": "Кол. на анк. оп.", "bbox_px": [949, 134, 999, 239]},
]

HAVAN_13 = [  # Технологические и конструктивные решения — the narrative
    {"text": "2. ТЕХНОЛОГИЧЕСКИЕ И КОНСТРУКТИВНЫЕ РЕШЕНИЯ. ИСКУССТВЕННЫЕ СООРУЖЕНИЯ",
     "bbox_px": [232, 60, 1066, 80]},
    {"text": "2.1 Общие данные", "bbox_px": [562, 85, 742, 112]},
    {"text": "Строительство отпаечной ВЛ 0,4 кВ Л.2 КТП -601",
     "bbox_px": [216, 263, 1138, 291]},
]

CHULP_32 = [  # route plan: mark + callout, few words, wide
    {"text": "Провод СИП-4 4х16 L=40м", "bbox_px": [1415, 435, 1911, 474]},
    {"text": "План трассы", "bbox_px": [200, 60, 400, 90]},
]

UNRECOGNISED = [
    {"text": "Какая-то страница без маркеров", "bbox_px": [0, 0, 300, 20]},
]


class PageClassifierTests(unittest.TestCase):
    def test_tep_table_page_is_labelled_as_technical_indicators(self):
        labels = labels_by_name(classify_page(22, CHULP_22))
        self.assertIn("technical_indicators", labels)

    def test_technical_economic_page_is_labelled(self):
        labels = labels_by_name(classify_page(24, CHULP_24))
        self.assertIn("technical_economic", labels)

    def test_grounding_scheme_is_not_mistaken_for_a_table(self):
        labels = labels_by_name(classify_page(36, CHULP_36))
        self.assertIn("grounding", labels)

    def test_specification_page_is_labelled(self):
        labels = labels_by_name(classify_page(27, HAVAN_27))
        self.assertIn("specification", labels)
        self.assertIn("support_type_specification", labels)

    def test_support_specific_spec_requires_explicit_type_reference(self):
        labels = labels_by_name(classify_page(24, HAVAN_24))
        self.assertIn("support_type_reference", labels)
        evidence = labels["support_type_reference"]["evidence"]
        self.assertTrue(any("П11" in item["text"] and "СВ-110-5" in item["text"]
                            for item in evidence))

    def test_grounding_spec_and_category_markers_are_not_collapsed(self):
        labels = labels_by_name(classify_page(26, HAVAN_26))
        self.assertIn("grounding", labels)
        self.assertIn("support_category_specification", labels)
        self.assertEqual(set(labels["support_category_specification"]["matched_markers"]), {
            "спецификация материалов заземления опор",
            "промежуточная опора",
            "анкерная опора",
        })

    def test_title_alone_does_not_claim_support_category_columns(self):
        labels = labels_by_name(classify_page(26, HAVAN_26[:1]))
        self.assertIn("grounding", labels)
        self.assertNotIn("support_category_specification", labels)

    def test_narrative_page_is_labelled_as_explanatory_note(self):
        labels = labels_by_name(classify_page(13, HAVAN_13))
        self.assertIn("explanatory_note", labels)

    def test_plan_page_is_labelled(self):
        labels = labels_by_name(classify_page(32, CHULP_32))
        self.assertIn("route_plan", labels)

    def test_a_page_can_carry_more_than_one_label(self):
        """A sheet may hold both a narrative and a table; BR/module 3."""
        labels = labels_by_name(classify_page(22, CHULP_22))
        self.assertIn("strip_of_earth", labels)
        self.assertIn("technical_indicators", labels)

    def test_unrecognised_page_gets_no_label(self):
        self.assertEqual(classify_page(99, UNRECOGNISED), [])

    def test_empty_page_gets_no_label(self):
        self.assertEqual(classify_page(1, []), [])

    def test_label_is_never_inferred_from_the_page_number(self):
        """Two different pages with the same number kind stay distinguishable."""
        self.assertNotEqual(classify_page(24, CHULP_24), classify_page(24, CHULP_36))

    def test_every_label_carries_its_evidence(self):
        labels = classify_page(22, CHULP_22)
        self.assertTrue(labels)
        for label in labels:
            with self.subTest(label=label["label"]):
                self.assertTrue(label["evidence"])
                self.assertTrue(label["matched_markers"])
                self.assertTrue(label["evidence"][0]["text"].strip())
                self.assertEqual(label["evidence"][0]["source"], "ocr")

    def test_classify_pages_covers_every_given_page(self):
        result = classify_pages([
            {"page": 22, "blocks": CHULP_22},
            {"page": 24, "blocks": CHULP_24},
            {"page": 99, "blocks": UNRECOGNISED},
        ])
        self.assertEqual(sorted(result), [22, 24, 99])
        self.assertTrue(result[22])
        self.assertEqual(result[99], [])

    def test_native_text_object_form_is_accepted_by_batch_api(self):
        result = classify_pages([{
            "page": 6,
            "native_text": {"text": "ЗАДАНИЕ НА ПРОЕКТИРОВАНИЕ ОБЪЕКТА",
                            "blocks": [{"text": "ЗАДАНИЕ НА ПРОЕКТИРОВАНИЕ ОБЪЕКТА",
                                        "bbox_pt": [10, 20, 300, 50]}]},
            "ocr": {"status": "not_needed", "engine": None, "blocks": []},
        }])
        label = labels_by_name(result[6])["design_assignment"]
        self.assertEqual(label["evidence"][0]["bbox_pt"], [10, 20, 300, 50])

    def test_native_text_pages_are_classified_too(self):
        """A page with live text is classified from that text, not from OCR."""
        pages = [{"page": 6, "native_text": "ЗАДАНИЕ НА ПРОЕКТИРОВАНИЕ ОБЪЕКТА",
                  "blocks": []}]
        result = classify_pages(pages)
        self.assertIn("design_assignment", labels_by_name(result[6]))

    def test_native_and_ocr_evidence_are_kept_separate(self):
        labels = classify_page(
            24,
            [{"text": "Ведомость координат опор", "bbox_px": [1, 2, 30, 40]}],
            native_text="ЗАДАНИЕ НА ПРОЕКТИРОВАНИЕ ОБЪЕКТА",
            native_blocks=[{"text": "ЗАДАНИЕ НА ПРОЕКТИРОВАНИЕ ОБЪЕКТА",
                            "bbox_pt": [1, 2, 30, 40]}],
            ocr_engine="TestOCR",
        )
        by_name = labels_by_name(labels)
        self.assertEqual(by_name["design_assignment"]["evidence"][0]["source"],
                         "native_text")
        self.assertEqual(by_name["design_assignment"]["evidence"][0]["bbox_pt"],
                         [1, 2, 30, 40])
        self.assertEqual(by_name["coordinate_schedule"]["evidence"][0]["source"],
                         "ocr")
        self.assertEqual(by_name["coordinate_schedule"]["evidence"][0]["bbox_px"],
                         [1, 2, 30, 40])
        self.assertEqual(by_name["coordinate_schedule"]["evidence"][0]["engine"],
                         "TestOCR")

    def test_marker_can_span_adjacent_ocr_blocks(self):
        labels = classify_page(9, [
            {"text": "ЗАДАНИЕ НА", "bbox_px": [1, 2, 30, 20]},
            {"text": "ПРОЕКТИРОВАНИЕ ОБЪЕКТА", "bbox_px": [1, 21, 30, 40]},
        ])
        by_name = labels_by_name(labels)
        self.assertIn("design_assignment", by_name)
        evidence = by_name["design_assignment"]["evidence"]
        self.assertTrue(any(item["source"] == "ocr" for item in evidence))

    def test_marker_is_not_assembled_from_distant_page_blocks(self):
        labels = classify_page(10, [
            {"text": "Ведомость", "bbox_px": [10, 10, 110, 30]},
            {"text": "объемов", "bbox_px": [10, 400, 110, 420]},
            {"text": "работ", "bbox_px": [10, 900, 90, 920]},
        ])
        self.assertNotIn("work_schedule", labels_by_name(labels))


if __name__ == '__main__':
    unittest.main()