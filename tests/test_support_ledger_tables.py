"""Real-ledger proofs and rejection paths for support ledger tables.

The committed 7161761 delivery carries the «Сводная ведомость опор» on the
plan-trace page: the one ведомость that enumerates concrete опоры with their
marks and counts. These tests keep the proven positive example honest — the
count must equal the enumeration, the parent must be the numbered опора, and
the I..IV «Количество на опору» specification must stay unbound.
"""
import json
import tempfile
import unittest
from pathlib import Path

from ai36_pdf.contracts import Candidate, Provenance
from ai36_pdf.mapping import map_structured_facts
from ai36_pdf.structured_facts import build_structured_facts
from ai36_pdf.support_ledger_tables import (
    _fact,
    _refresh_entities,
    apply_support_ledger_marks,
    collect_support_ledger_tables,
    plan_ledger_support_rows,
)
from ai36_pdf.support_quantity_tables import (
    apply_support_quantity_materials,
    support_quantity_rows,
)
from ai36_pdf.template import export_workbook

REPO = Path(__file__).resolve().parents[1]


def _artifacts_root():
    """Resolve the checkout that carries the committed delivery artifacts.

    The tests also run from a linked worktree whose sibling checkout holds
    ``artifacts/``; the first candidate with the real 7161761 delivery wins.
    """
    marker = 'artifacts/deliveries/batch5_20261103.v1/incoming/7161761/extracted_document.json'
    for candidate in (REPO, *list(REPO.parents)[:2]):
        if (candidate / marker).is_file():
            return candidate
    return REPO


ROOT = _artifacts_root()
BATCH = ROOT / 'artifacts/deliveries/batch5_20261103.v1'
EXTRACTED_7161761 = BATCH / 'incoming/7161761/extracted_document.json'
PROFILE_PATH = ROOT / 'artifacts/templates/canonical_template_profile.v10.json'
TEMPLATE_PATH = ROOT / 'artifacts/templates/canonical_blank.v10.xlsx'
SHEET = 'ВЛ-6-10кВ'


def _load(path):
    if not path.is_file():
        raise unittest.SkipTest(f'{path.name} is not available in this checkout')
    return json.loads(path.read_text('utf-8'))


class RealSupportLedgerTests(unittest.TestCase):
    """The committed 7161761 delivery is the real end-to-end evidence."""

    @classmethod
    def setUpClass(cls):
        cls.extracted = _load(EXTRACTED_7161761)
        cls.profile = _load(PROFILE_PATH)
        if not TEMPLATE_PATH.is_file():
            raise unittest.SkipTest('canonical blank template is not available')
        cls.ledger = collect_support_ledger_tables(cls.extracted)

    def test_two_ledgers_parse_with_footer_totals(self):
        tables = {table['group_label']: table for table in self.ledger['tables']}
        self.assertEqual(tables['Одноцепные ВЛЗ-10кВ']['footer_total'], 14)
        self.assertEqual(tables['Одноцепные ВЛИ-0.4кВ']['footer_total'], 12)
        self.assertEqual(tables['Одноцепные ВЛЗ-10кВ']['sheet_hint'], SHEET)
        self.assertEqual(tables['Одноцепные ВЛИ-0.4кВ']['sheet_hint'], 'ВЛ-0,4кВ')
        self.assertEqual(self.ledger['issues'], [])

    def test_vlz_rows_enumerate_specific_supports_with_matched_counts(self):
        table = next(table for table in self.ledger['tables']
                     if table['group_label'] == 'Одноцепные ВЛЗ-10кВ')
        rows = {(row['mark_raw'], tuple(row['numbers'])): row for row in table['rows']}
        self.assertEqual(set(rows), {
            ('П20-1Н', ('3', '4', '5', '6', '7', '11', '12', '13')),
            ('ПП10-2', ('9', '10')),
            ('УА20-1Н 70 °', ('2', '8')),
            ('А20-1Н', ('1', '14')),
        })
        for (mark, numbers), row in rows.items():
            self.assertEqual(row['enumeration_status'], 'count_matches_enumeration')
            self.assertEqual(row['status'], 'verified_source')
            self.assertEqual(row['count_value'], len(numbers))
            self.assertIn('СВЗ 105-5', row['name_raw'])
            for cell in ('n_opor', 'mark', 'count'):
                self.assertIsNotNone(row['cell_bboxes'][cell]['bbox_px'])

    def test_end_to_end_writes_mark_and_count_into_engineering_columns(self):
        import openpyxl
        facts = build_structured_facts(self.extracted, [])
        bindings = {'bindings': [], 'row_entities': {SHEET: {}}}
        review = {'sheet': SHEET, 'rows': []}
        facts, bindings, review = plan_ledger_support_rows(
            self.extracted, facts, bindings, review, self.profile, ledger=self.ledger)
        facts, bindings, review = apply_support_ledger_marks(
            self.extracted, facts, bindings, review, self.profile, ledger=self.ledger)
        by_number = {record.get('support_number'): record
                     for record in review['support_ledger_bindings']}
        # The proven pair: опора №1 is enumerated in the ВЛЗ row «1, 14».
        self.assertEqual(by_number['1']['mark'], 'А20-1Н')
        self.assertEqual(by_number['1']['count'], 1)
        self.assertEqual(by_number['1']['group_label'], 'Одноцепные ВЛЗ-10кВ')
        self.assertEqual(by_number['1']['status'], 'written')
        self.assertEqual(by_number['1']['target_cells'], ['P13', 'Q13'])
        # The ВЛИ ledger also numbers a «1» (mark УА23); it must not leak here.
        self.assertNotEqual(by_number['1']['mark'], 'УА23')
        self.assertEqual(by_number['2']['mark'], 'УА20-1Н 70 °')
        self.assertEqual(by_number['3']['mark'], 'П20-1Н')
        for number in ('6', '7', '8', '9', '10', '11', '12', '13', '14'):
            self.assertIn(by_number[number]['status'],
                          ('parent_unresolved', 'ROW_CAPACITY_EXCEEDED'))
        mapped = map_structured_facts(facts, self.profile,
                                      bindings=bindings['bindings'],
                                      row_entities=bindings['row_entities'])
        writes = {write['cell']: write['value'] for write in mapped['writes']}
        self.assertEqual(writes['P13'], 'А20-1Н')
        self.assertEqual(writes['Q13'], 1)
        self.assertEqual(writes['O13'], '№1')
        self.assertEqual(writes['P45'], 'П20-1Н')
        self.assertEqual(writes['Q45'], 1)
        blocked = {issue['code'] for issue in mapped['review_issues']}
        self.assertNotIn('TARGET_HEADER_MISMATCH', blocked)
        self.assertNotIn('ROW_ENTITY_MISMATCH', blocked)
        # Real workbook export through the production writer.
        with tempfile.TemporaryDirectory(prefix='ledger_test_') as tmp:
            output = Path(tmp) / '7161761_ledger_test.xlsx'
            result = export_workbook(TEMPLATE_PATH, output, self.profile,
                                    writes=mapped['writes'])
            self.assertEqual(result['validation_report']['template_integrity'], 'passed')
            book = openpyxl.load_workbook(output)
            sheet = book[SHEET]
            self.assertEqual(sheet['O13'].value, '№1')
            self.assertEqual(sheet['P13'].value, 'А20-1Н')
            self.assertEqual(sheet['Q13'].value, 1)
            self.assertEqual(sheet['P45'].value, 'П20-1Н')
            self.assertEqual(sheet['Q61'].value, 1)

    def test_variant_i_iv_specification_stays_unbound(self):
        """Pages 32-33 quantity columns are per Тип I..IV, not per опора."""
        flat = support_quantity_rows(self.extracted, pages={32, 33})
        self.assertTrue(flat)
        self.assertTrue(all(row['parent_reference'] is None for row in flat))
        self.assertTrue(all(row['parent_variant'] in {'I', 'II', 'III', 'IV'} for row in flat))
        facts = build_structured_facts(self.extracted, [])
        bindings = {'bindings': [], 'row_entities': {SHEET: {}}}
        review = {'sheet': SHEET}
        facts, bindings, review = apply_support_quantity_materials(
            self.extracted, facts, bindings, review, self.profile,
            variant_parents={}, pages={32, 33})
        statuses = {record['status'] for record in review['support_quantity_bindings']}
        self.assertTrue(statuses)
        self.assertTrue(statuses <= {'parent_variant_unproven', 'quantity_review_required'})
        self.assertEqual(facts['facts'], [])
        self.assertEqual(bindings['bindings'], [])


def _word(text, x0, y0, x1, y1):
    return {'text': text, 'bbox_pt': [float(x0), float(y0), float(x1), float(y1)]}


def _ledger_fixture(rows, *, footer_total=None):
    """A synthetic «Сводная ведомость опор» in the real page-28 geometry.

    Each row is ``(numbers, mark, count)``; the mark carries its «Шифр …»
    designation line exactly like the committed drawing sheet, so the type
    column keeps the width that separates it from «Наименование».
    """
    words = [
        _word('Сводная', 4433, 40, 4470, 53), _word('ведомость', 4471, 40, 4520, 53),
        _word('опор', 4521, 40, 4543, 53),
        _word('N', 4277, 79, 4286, 91), _word('опор', 4286, 79, 4310, 91),
        _word('Тип', 4396, 78, 4415, 90), _word('опоры,', 4415, 78, 4436, 90),
        _word('лист', 4366, 92, 4391, 104), _word('типового', 4391, 92, 4436, 104),
        _word('проекта', 4436, 92, 4476, 104),
        _word('Наименование', 4568, 79, 4660, 91), _word('Кол.', 4725, 79, 4740, 91),
        _word('Одноцепные', 4438, 120, 4491, 132), _word('ВЛЗ-10кВ', 4493, 120, 4540, 132),
    ]
    top = 150
    for numbers, mark, count in rows:
        x = 4247.0
        for token in numbers:
            width = 4.5 * len(token) + 1
            words.append(_word(token, x, top, x + width, top + 12))
            x += width + 0.5
        mark_width = 4.5 * len(mark) + 1
        words.append(_word(mark, 4363, top - 8, 4363 + mark_width, top + 4))
        words.append(_word('Шифр', 4363, top + 4, 4382, top + 16))
        words.append(_word('27.0002-02', 4391, top + 4, 4437, top + 16))
        nx = 4481.0
        for part in ('Опора', 'на', 'базе', 'стоек'):
            width = 7.5 * len(part) + 1
            words.append(_word(part, nx, top - 8, nx + width, top + 4))
            nx += width + 8
        count_width = 4.5 * len(count) + 1
        words.append(_word(count, 4728, top, 4728 + count_width, top + 12))
        top += 44
    if footer_total is not None:
        text = str(footer_total)
        words.extend([_word('Всего', 4639, top, 4666, top + 12),
                      _word('опор:', 4668, top, 4691, top + 12),
                      _word(text, 4728, top, 4728 + 4.5 * len(text) + 1, top + 12)])
    page = {'page': 1,
            'native_text': {'blocks': [{'text': ' '.join(word['text'] for word in words),
                                        'bbox_pt': [4200, 30, 4800, top + 20]}]},
            'render': {'dpi': 150}}
    extracted = {'schema_version': '1.0',
                 'document': {'path': 'fixture.pdf', 'sha256': 'ab' * 32, 'page_count': 1},
                 'pages': [page]}

    def reader(current_extracted, current_page):
        return list(words), None

    return extracted, reader


_WIDE_NUMBERS = ('3,', '4,', '5,', '6,', '7,', '11,', '12,', '13')


def _discovery_label_fact(entity):
    proof = (Provenance('ab' * 32, 1, None, 'direct_text', 'pymupdf.words', {}, 150),)
    return _fact('support.drawing_label', entity,
                 Candidate('№3', '№3', None, 'support_drawing_label',
                           'document_text', proof, None, None),
                 rule_id='fixture.discovery.v1')


class LedgerRejectionTests(unittest.TestCase):
    """A row is written only when its count matches its enumeration."""

    def _run(self, rows, *, footer_total=None, pre_entity=None, occupy_mark_cell=False):
        extracted, reader = _ledger_fixture(rows, footer_total=footer_total)
        profile = _load(PROFILE_PATH)
        ledger = collect_support_ledger_tables(extracted, words_reader=reader)
        facts = build_structured_facts(extracted, [])
        bindings = {'bindings': [], 'row_entities': {SHEET: {}}}
        review = {'sheet': SHEET, 'rows': []}
        if pre_entity is not None:
            facts['facts'].append(_discovery_label_fact(pre_entity))
            _refresh_entities(extracted, facts)
            bindings['row_entities'][SHEET]['13'] = pre_entity
        facts, bindings, review = plan_ledger_support_rows(
            extracted, facts, bindings, review, profile, ledger=ledger)
        if occupy_mark_cell:
            existing = next(f for f in facts['facts']
                            if f['field_key'] == 'support.drawing_label')
            bindings['bindings'].append(
                {'fact_id': existing['fact_id'], 'entity_id': existing['entity_id'],
                 'sheet': SHEET, 'cell': 'P13', 'row': 13, 'row_role': 'support',
                 'semantic_header_path':
                     'Характеристики строящегося/реконструируемого объекта / Марка'})
        facts, bindings, review = apply_support_ledger_marks(
            extracted, facts, bindings, review, profile, ledger=ledger)
        return ledger, facts, bindings, review

    def test_count_mismatch_row_is_not_written(self):
        ledger, facts, bindings, review = self._run(
            [(('3,', '4,', '5,', '6,', '7,', '11,', '12,', '13'), 'П20-1Н', '7')], footer_total=7)
        self.assertEqual(ledger['tables'][0]['rows'][0]['enumeration_status'],
                         'count_enumeration_mismatch')
        self.assertEqual(review['support_ledger_rows'], [])
        self.assertEqual(review['support_ledger_bindings'], [])
        self.assertEqual([f for f in facts['facts'] if f['field_key'] == 'support.plan_mark'], [])

    def test_range_enumeration_row_is_rejected_with_issue(self):
        ledger, facts, bindings, review = self._run(
            [(('3,', '4,', '5,', '6,', '7,', '11,', '12,', '13'), 'П20-1Н', '8'),
             (('1-14',), 'А20-1Н', '2'),
             (('7,', '8'), 'УА20-1Н', '2')], footer_total=2)
        issues = [issue for issue in ledger['issues']
                  if issue['code'] == 'ledger_n_opor_line_skipped']
        self.assertTrue(any('1-14' in issue['raw_text'] for issue in issues))
        planned = {record.get('support_number'): record.get('status')
                   for record in review['support_ledger_rows']}
        self.assertNotIn('14', planned)
        written = {record['support_number'] for record in review['support_ledger_bindings']
                   if record.get('status') == 'written'}
        self.assertEqual(written, {'7', '8'})

    def test_parent_number_conflict_is_rejected(self):
        ledger, facts, bindings, review = self._run(
            [(('3,', '4,', '5,', '6,', '7,', '11,', '12,', '13'), 'П20-1Н', '8'),
             (('3,', '6,', '9,', '10,', '11,', '12,', '13,', '14'), 'УА20-1Н', '8')],
            footer_total=16, pre_entity='support:abababababab:local:3')
        planned = {record.get('support_number'): record.get('status')
                   for record in review['support_ledger_rows']}
        self.assertNotIn('3', planned)
        record = next(r for r in review['support_ledger_bindings']
                      if r.get('entity_id') == 'support:abababababab:local:3')
        self.assertEqual(record['status'], 'ledger_parent_conflict')
        self.assertEqual([b for b in bindings['bindings'] if b['cell'] in ('P13', 'Q13')], [])

    def test_occupied_mark_cell_blocks_the_atomic_pair(self):
        ledger, facts, bindings, review = self._run(
            [(('3,', '4,', '5,', '6,', '7,', '11,', '12,', '13'), 'П20-1Н', '8')],
            footer_total=8, pre_entity='support:abababababab:local:3',
            occupy_mark_cell=True)
        entity = 'support:abababababab:local:3'
        record = next(r for r in review['support_ledger_bindings']
                      if r.get('support_number') == '3')
        self.assertEqual(record['status'], 'cell_occupied')
        # Atomicity: the count must not be written without its mark.
        self.assertEqual([f for f in facts['facts'] if f['field_key'] == 'support.object_count'
                          and f['entity_id'] == entity], [])
        self.assertNotIn('Q13', [b['cell'] for b in bindings['bindings']])

    def test_apply_binds_an_existing_parent_row(self):
        entity = 'support:abababababab:local:3'
        ledger, facts, bindings, review = self._run(
            [(('3,', '4,', '5,', '6,', '7,', '11,', '12,', '13'), 'П20-1Н', '8')],
            footer_total=8, pre_entity=entity)
        record = next(r for r in review['support_ledger_bindings'] if r.get('entity_id') == entity)
        self.assertEqual(record['status'], 'written')
        self.assertEqual(record['target_cells'], ['P13', 'Q13'])
        cells = {b['cell']: b for b in bindings['bindings']}
        self.assertEqual(cells['P13']['entity_id'], entity)
        self.assertEqual(cells['Q13']['entity_id'], entity)
        mark = next(f for f in facts['facts']
                    if f['field_key'] == 'support.plan_mark' and f['entity_id'] == entity)
        self.assertEqual(mark['normalized_value'], 'П20-1Н')
        count = next(f for f in facts['facts']
                     if f['field_key'] == 'support.object_count' and f['entity_id'] == entity)
        self.assertEqual(count['normalized_value'], 1)
        self.assertTrue(count['derivation_id'])
        # The ledger-planned rows never duplicate the already-parented number.
        planned = {record.get('support_number') for record in review['support_ledger_rows']
                   if record.get('status') == 'planned_from_ledger'}
        self.assertNotIn('3', planned)
