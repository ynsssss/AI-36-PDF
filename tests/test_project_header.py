"""Project header from the design assignment (native text, no OCR).

Real Havan pages 6-7 carry live text:
  p6: 'Договор ТП №2026/ПрЭС/26253/Т88', 'уровень напряжения 0.38 кВ',
       'Вид работ: Капитальное строительство', 'Строительство ВЛ 0,4кВ КТП -601'
  p7: 'ВЛ-0,4кВ Л.2 КТП-601', 'Уровень напряжения: 0,38 кВ.'

These feed the target Excel header row: наименование проекта, вид/тип объекта,
уровень напряжения, технические решения. The assignment is the scope source
(BR003/BR028), so its values are recorded as document_text candidates, not as
confirmed engineering facts.
"""

import unittest

from ai36_pdf.project_header import extract_project_header

# Verbatim strings from ПРД Хаванский А. О Т88-06.pdf pages 6 and 7.
PAGE_6 = """«УТВЕРЖДАЮ»
Главный инженер Верхнеуслонского РЭС
филиала АО «Сетевая компания» -
«Приволжские электрические сети»
ЗАДАНИЕ
НА ПРОЕКТИРОВАНИЕ ОБЪЕКТА
(ДО 35 КВ)
Строительство ВЛ 0,4кВ КТП -601
1.
Основание для проектирования
План капитального строительства по филиалу АО «Сетевая компания» Приволжские
электрические сети. Договор ТП №2026/ПрЭС/26253/Т88, заявитель – Хаванский Антон
Олегович, электроснабжение объекта – Жилой дом, расположенного по адресу: Респ
Татарстан, р-н Верхнеуслонский, с Нижний Услон, ул Энергетиков (кадастровый номер
участка 16:15:130109:320),
2.
Вид работ:
Капитальное строительство
6.
§
Основные технико-экономические показатели объекта:
§
Максимальная мощность 15.0 кВт, уровень напряжения 0.38 кВ;
§
ПС 35 Нижний Услон ВЛ 10 кВ №6 Нижний Услон-Завод к проектируемой опоре ВЛ 0.4
кВ Л.2 КТП- 601
9.
В составе проекта обосновать и выполнить Технические решения в полном объеме, в
том числе:
Строительно-монтажные работы:
§
Монтаж ВЩУ 0,4 кВ со средством коммерческого учета электрической энергии
(мощности) трехфазного прямого включения* монтаж спуска с опоры ВЛ 0,4 кВ (отпайка
от СИП)
§
Строительство ВЛ 0,4кВ проводом СИП 4х16мм2 от опоры №78 ВЛ 0,4 кВ Л.2 КТП -601,
ориентировочной протяжённостью 0,045 км
"""

PAGE_7 = """ВЛ-0,4кВ Л.2
КТП-601
Заявитель: Хаванский Антон Олегович
Адрес объекта:    Респ Татарстан, р-н Верхнеуслонский, с Нижний Услон, ул Энергетиков (кадастровый номер участка
16:15:130109:320)
                           Заявленная мощность: 15,0 кВт. Уровень напряжения: 0,38 кВ. Категория надежности электроснабжения: III.

1.Строительство ВЛ 0,4кВ проводом СИП 4х16мм2
 от опоры №78 ВЛ 0,4 кВ Л.2 КТП-601, ориентировочной
протяжённостью 0,045 км
2.Организация автоматизированного трехфазного учета  на
проектируемой опоре  ВЛ 0,4 кВ Л.2 КТП- 601 (ТОМ 2)
Опора №78
"""


def header_from(count=2):
    """Run the extractor over the first `count` assignment pages."""
    return extract_project_header([
        {"page": 6, "text": PAGE_6, "method": "direct_text", "engine": "PyMuPDF"},
        {"page": 7, "text": PAGE_7, "method": "direct_text", "engine": "PyMuPDF"},
    ][:count])


class ProjectHeaderTests(unittest.TestCase):
    def test_contract_number_becomes_the_project_name(self):
        header = header_from(2)
        self.assertIn("project.title", header)
        entry = header["project.title"]
        self.assertIn("2026/ПрЭС/26253/Т88", entry["value"])
        self.assertEqual(entry["page"], 6)
        self.assertEqual(entry["method"], "direct_text")

    def test_voltage_level_is_normalized_to_the_target_scale(self):
        header = header_from(2)
        entry = header["project.voltage_level_kv"]
        # The assignment writes 0.38 кВ; the target Excel column holds 0.38.
        self.assertEqual(entry["value"], "0.38")
        self.assertEqual(entry["unit"], "kV")

    def test_voltage_level_accepts_the_comma_decimal_form(self):
        header = header_from(2)
        entry = header["project.voltage_level_kv"]
        self.assertNotIn(",", entry["value"])

    def test_work_type_is_read_from_the_assignment_scope(self):
        header = header_from(2)
        self.assertEqual(header["project.work_kind"]["value"], "Капитальное строительство")

    def test_object_type_is_the_scope_line_not_the_sheet_name(self):
        """'Строительство ВЛ 0,4кВ КТП -601' — the object, not 'Строительство ВЛ 0,4кВ'."""
        header = header_from(2)
        entry = header["project.object_type"]
        self.assertEqual(entry["value"], "Строительство ВЛ 0,4кВ КТП -601")

    def test_line_name_is_read_from_the_assignment(self):
        header = header_from(2)
        self.assertEqual(header["project.line_name"]["value"], "ВЛ-0,4кВ Л.2 КТП-601")

    def test_reliability_category_is_recorded(self):
        header = header_from(2)
        self.assertEqual(header["project.reliability_category"]["value"], "III")

    def test_no_field_is_extracted_without_a_target_column(self):
        """The delivered sheet has no kW column, so power stays unextracted."""
        header = header_from(2)
        self.assertNotIn("project.power_kw", header)

    def test_supply_point_is_recorded_from_the_assignment(self):
        header = header_from(2)
        entry = header["project.supply_point"]
        self.assertIn("ПС 35", entry["value"])
        self.assertIn("Нижний Услон", entry["value"])

    def test_every_entry_carries_page_and_method(self):
        header = header_from(2)
        self.assertTrue(header, "the assignment must yield at least one field")
        for key, entry in header.items():
            with self.subTest(key=key):
                self.assertIsInstance(entry["page"], int)
                self.assertEqual(entry["method"], "direct_text")
                self.assertTrue(entry["value"].strip())

    def test_assignment_length_is_not_taken_as_the_scope_length(self):
        """0,045 км on the assignment is an orientation, never the scope length."""
        header = header_from(2)
        self.assertNotIn("project.route_length_km", header)
        self.assertNotIn("project.wire_length_km", header)

    def test_missing_page_text_yields_nothing_rather_than_guessing(self):
        header = extract_project_header([])
        self.assertEqual(header, {})

    def test_page_without_assignment_text_yields_nothing(self):
        header = extract_project_header([
            {"page": 1, "text": "АССОЦИАЦИЯ САМОРЕГУЛИРУЕМЫХ ОРГАНИЗАЦИЙ",
             "method": "direct_text", "engine": "PyMuPDF"},
        ])
        self.assertEqual(header, {})


if __name__ == '__main__':
    unittest.main()