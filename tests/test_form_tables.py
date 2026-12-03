"""Grid evidence never invents a fact and never hides a weak reading."""
import unittest

from ai36_pdf.form_tables import (
    FormTable, attach_cell_evidence, cell_records,
)
from ai36_pdf.project_document_facts import _plate_facts
from ai36_pdf.table_cells import _ocr_shape, _rule_groups


def cell(text, conf=None, x=0):
    # Same normalized shape ``_forms_from_record`` hands to FormTable.
    return {'text': text, 'box': (x, 0, x + 40, 10), 'conf': conf, 'alts': []}


def table(rows, *, page=4, kind='tep', conf=None):
    return FormTable(
        table_id=f'p{page}:table:0', page=page, kind=kind, source='vector',
        bbox=(0, 0, 200, 100),
        header=[cell('№', conf), cell('Наименование', conf),
                cell('Ед.', conf), cell('Кол.', conf)],
        columns={'pos': 0, 'name': 1, 'unit': 2, 'qty': 3},
        rows=[[cell(str(i + 1), conf), cell(name, conf),
               cell(unit, conf), cell(qty, conf)]
              for i, (name, unit, qty) in enumerate(rows)],
    )


class CellEvidenceTests(unittest.TestCase):
    def test_complete_row_becomes_evidence(self):
        fact = {'refs': ['p4:native_text:2'],
                'raw': 'Строительная длина ВЛ-0,4 кВ\nм\n649'}
        counts = attach_cell_evidence([fact], [table([('Строительная длина ВЛ-0,4 кВ', 'м', '649')])])
        self.assertEqual(counts['cells'], 3)
        self.assertEqual({c['text'] for c in fact['cells']},
                         {'Строительная длина ВЛ-0,4 кВ', 'м', '649'})
        self.assertTrue(all(c['conf'] is None for c in fact['cells']))

    def test_single_matching_cell_is_not_evidence(self):
        fact = {'refs': ['p4:native_text:2'], 'raw': 'м'}
        attach_cell_evidence([fact], [table([('Строительная длина', 'м', '649')])])
        self.assertNotIn('cells', fact)

    def test_cell_on_another_page_is_not_evidence(self):
        fact = {'refs': ['p7:native_text:0'], 'raw': 'Строительная длина\nм\n649'}
        attach_cell_evidence([fact], [table([('Строительная длина', 'м', '649')])])
        self.assertNotIn('cells', fact)

    def test_low_confidence_cell_is_review_only(self):
        fact = {'refs': ['p4:ocr:0'], 'raw': 'Строительная длина\nм\n649'}
        counts = attach_cell_evidence(
            [fact], [table([('Строительная длина', 'м', '649')], conf=0.41)])
        self.assertNotIn('cells', fact)
        self.assertEqual(counts['review'], 3)
        self.assertEqual(len(fact['cell_review']), 3)

    def test_records_keep_confidence_and_reference(self):
        records = cell_records([table([('Длина', 'м', '649')], conf=0.9)])
        record = records['p4:table:0:r1c3']
        self.assertEqual(record['method'], 'table_cell')
        self.assertEqual(record['text'], '649')
        self.assertAlmostEqual(record['conf'], 0.9)
        self.assertEqual(record['box'], [0, 0, 40, 10])


def plates_table(*, source='vector', conf=None):
    return FormTable(
        table_id='p4:table:0', page=4, kind='plates', source=source,
        bbox=(0, 0, 200, 100),
        header=[cell('№', conf), cell('Наименование плаката', conf),
                cell('Количество плакатов, шт.', conf)],
        columns={'name': 1, 'qty': 2},
        rows=[[cell('№3', conf), cell('ВЛ-0,4 кВ (с охран.зоной)', conf),
               cell('6', conf)]],
        caption='Заявка на плакаты безопасности по ВЛ и ТП',
    )


def poster_document(block_text):
    block = {'text': block_text, 'bbox_pt': (0, 0, 200, 60)}
    document = {'pages': [{'page': 4,
                           'native_text': {'blocks': [block]},
                           'ocr': {'blocks': []}}]}
    index = {'p4:native_text:0': {'text': block_text, 'page': 4,
                                  'method': 'native_text'}}
    return document, index


class PlateFactTests(unittest.TestCase):
    def test_row_is_published_only_when_every_cell_is_a_block_line(self):
        document, index = poster_document(
            '№3\nВЛ-0,4 кВ (с охран.зоной)\n6')
        facts = list(_plate_facts(document, index, [plates_table()]))
        self.assertEqual(len(facts), 1)
        self.assertEqual(facts[0]['value'], 6)
        self.assertEqual(facts[0]['unit'], 'шт')
        self.assertEqual(facts[0]['role'], 'poster.count')
        self.assertEqual(facts[0]['refs'], ['p4:native_text:0'])
        attach_cell_evidence(facts, [plates_table()])
        self.assertEqual({c['text'] for c in facts[0]['cells']},
                         {'№3', 'ВЛ-0,4 кВ (с охран.зоной)', '6'})

    def test_missing_name_line_produces_no_fact(self):
        document, index = poster_document('№3\n6')
        self.assertEqual(list(_plate_facts(document, index, [plates_table()])), [])

    def test_low_confidence_scan_is_a_refused_fact(self):
        document, index = poster_document(
            '№3\nВЛ-0,4 кВ (с охран.зоной)\n6')
        facts = list(_plate_facts(
            document, index, [plates_table(source='raster', conf=0.41)]))
        self.assertEqual(len(facts), 1)
        self.assertIsNone(facts[0]['value'])
        self.assertIn('ниже 0.6', facts[0]['withheld_reason'])


class RasterRuleGroupTests(unittest.TestCase):
    def test_second_table_with_other_edges_is_kept(self):
        rules = [(10, 0, 100), (20, 0, 100), (30, 0, 100),
                 (10, 60, 160), (20, 60, 160), (30, 60, 160)]
        groups = _rule_groups(rules)
        self.assertEqual(len(groups), 2)

    def test_fragment_of_two_rules_is_not_a_table(self):
        rules = [(10, 0, 100), (20, 0, 100), (30, 60, 160)]
        self.assertEqual(_rule_groups(rules), [])


class RasterOcrShapeTests(unittest.TestCase):
    def test_too_few_rows_never_becomes_a_table(self):
        self.assertFalse(_ocr_shape(5, [(0, 10), (10, 20), (20, 30)]))

    def test_wide_decorative_grid_is_not_read(self):
        self.assertFalse(_ocr_shape(25, [(i, i + 10) for i in range(4)]))
        self.assertFalse(_ocr_shape(20, [(i, i + 10) for i in range(9)]))

    def test_a_form_sized_grid_is_read(self):
        self.assertTrue(_ocr_shape(5, [(i, i + 10) for i in range(6)]))
        self.assertTrue(_ocr_shape(12, [(i, i + 10) for i in range(4)]))

    def test_group_gate_skips_ocr_for_a_two_row_block(self):
        from unittest.mock import patch
        from ai36_pdf.table_cells import _group_tables
        group = [(10, 0, 100), (20, 0, 100), (30, 0, 100)]
        with patch('ai36_pdf.table_cells._columns', return_value=[0, 10, 20, 30]), \
             patch('ai36_pdf.table_cells._row_cells') as row_cells:
            self.assertEqual(_group_tables(object(), 1, group, 0, 100), [])
        row_cells.assert_not_called()

    def test_group_gate_reads_a_four_row_block(self):
        from unittest.mock import patch
        from ai36_pdf.table_cells import _group_tables
        group = [(y, 0, 100) for y in (0, 10, 20, 30, 40)]
        cell = {'text': 'x', 'conf': 1.0, 'alts': []}
        with patch('ai36_pdf.table_cells._columns', return_value=[0, 10, 20, 30]), \
             patch('ai36_pdf.table_cells._row_cells', return_value=[cell] * 3) as row_cells, \
             patch('ai36_pdf.table_cells._title_block_stamp', return_value=True):
            self.assertEqual(_group_tables(object(), 1, group, 0, 100), [])
        self.assertEqual(row_cells.call_count, 4)


if __name__ == '__main__':
    unittest.main()
