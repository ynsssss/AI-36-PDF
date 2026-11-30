"""Real-ledger proofs and rejection paths for the apparatus ledger.

The committed 7161761 delivery carries the «Ведомость коммутационных и
заземляющих аппаратов» twice on the plan-trace page: rows enumerate concrete
опоры with an apparatus designation and a count. The positive example is the
atomic row «1, 14» / РЛНД-1-10- IV /400 УХЛ1 / Кол. 2 — exactly one
разъединитель on each enumerated опора. Everything else stays unresolved:
count mismatches are never distributed, ranges stay literal, «см. лист …»
cells are not product marks, a bare-number support entity never merges, and
foreign cells (the опора's own P/Q pair) are never touched.
"""
import json
import unittest
from pathlib import Path

from ai36_pdf.contracts import Candidate, Provenance
from ai36_pdf.structured_facts import build_structured_facts
from ai36_pdf.apparatus_ledger_tables import (
    apply_apparatus_ledger_equipment,
    collect_apparatus_ledger_tables,
)
from ai36_pdf.support_ledger_tables import (
    _fact,
    _refresh_entities,
    collect_support_ledger_tables,
    plan_ledger_support_rows,
)

REPO = Path(__file__).resolve().parents[1]


def _artifacts_root():
    """Resolve the checkout that carries the committed delivery artifacts."""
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


class RealApparatusLedgerTests(unittest.TestCase):
    """The committed 7161761 delivery is the real end-to-end evidence."""

    @classmethod
    def setUpClass(cls):
        cls.extracted = _load(EXTRACTED_7161761)
        cls.profile = _load(PROFILE_PATH)
        if not TEMPLATE_PATH.is_file():
            raise unittest.SkipTest('canonical blank template is not available')
        cls.apparatus = collect_apparatus_ledger_tables(cls.extracted)

    def test_two_apparatus_ledgers_parse_with_group_scopes(self):
        tables = {table['group_label']: table for table in self.apparatus['tables']}
        self.assertEqual(tables['Одноцепные ВЛЗ-10кВ']['sheet_hint'], SHEET)
        self.assertEqual(tables['Одноцепные ВЛИ-0.38кВ']['sheet_hint'], 'ВЛ-0,4кВ')
        self.assertEqual(self.apparatus['issues'], [])
        vlz = {(row['n_opor_raw'], row['mark_raw']): row
               for row in tables['Одноцепные ВЛЗ-10кВ']['rows']}
        self.assertEqual(vlz[('1, 14', 'РЛНД-1-10- IV /400 УХЛ1')]['enumeration_status'],
                         'count_matches_enumeration')
        self.assertEqual(vlz[('1, 14', 'РЛНД-1-10- IV /400 УХЛ1')]['count_value'], 2)
        self.assertEqual(vlz[('1, 14', 'ОПН-10/12/10/650 УХЛ1')]['enumeration_status'],
                         'count_enumeration_mismatch')
        self.assertEqual(vlz[('1-14', 'см. листы 12')]['enumeration_status'],
                         'enumeration_range_not_expanded')
        vli = {(row['n_opor_raw'], row['mark_raw']): row
               for row in tables['Одноцепные ВЛИ-0.38кВ']['rows']}
        self.assertEqual(vli[('1, 3, 6, 9, 12', 'см. лист 13')]['mark_status'],
                         'mark_cell_unparsed')
        self.assertEqual(vli[('1, 12', 'Ограничитель перенапряжения OPN 2 35-150 ПСК')]
                         ['enumeration_status'], 'count_enumeration_mismatch')
        for row in self.apparatus['rows']:
            self.assertEqual(row['status'], 'verified_source')
            for cell in ('n_opor', 'mark', 'name', 'count'):
                self.assertIsNotNone(row['cell_bboxes'][cell]['bbox_px'])

    def test_real_table_proves_mark_and_count_but_not_target_line(self):
        facts = build_structured_facts(self.extracted, [])
        bindings = {'bindings': [], 'row_entities': {SHEET: {}}}
        review = {'sheet': SHEET, 'rows': [], 'questions': []}
        facts, bindings, review = apply_apparatus_ledger_equipment(
            self.extracted, facts, bindings, review, self.profile,
            apparatus=self.apparatus)
        by_number = {record.get('support_number'): record
                     for record in review['apparatus_ledger_bindings']}
        # The proven pair: the atomic row «1, 14» Кол. 2 carries exactly one
        # разъединитель on each enumerated опора.
        self.assertEqual(by_number['1']['mark_raw'], 'РЛНД-1-10- IV /400 УХЛ1')
        self.assertEqual(by_number['1']['name_raw'], 'Разъединитель линейный трехполюсный 10кВ')
        self.assertEqual(by_number['1']['page'], 28)
        self.assertEqual(by_number['1']['group_label'], 'Одноцепные ВЛЗ-10кВ')
        self.assertEqual(by_number['1']['status'], 'apparatus_line_scope_unproven')
        self.assertIsNone(by_number['1']['row'])
        self.assertIsNone(by_number['1'].get('parent_entity_id'))
        self.assertEqual(by_number['1']['parent_status'], 'parent_support_entity_absent')
        self.assertEqual(by_number['14']['status'], 'apparatus_line_scope_unproven')
        self.assertIsNone(by_number['14']['row'])
        # The ОПН row (Кол. 1 vs «1, 14») never distributes and never writes.
        statuses = {(record['n_opor_raw'], record['mark_raw']): record['status']
                    for record in review['apparatus_ledger_bindings']}
        self.assertEqual(statuses[('1, 14', 'ОПН-10/12/10/650 УХЛ1')],
                         'count_enumeration_mismatch')
        self.assertEqual(statuses[('1-14', 'см. листы 12')],
                         'enumeration_range_not_expanded')
        self.assertEqual(statuses[('1, 3, 6, 9, 12', 'см. лист 13')], 'mark_cell_unparsed')
        # The ВЛИ group belongs to the ВЛ-0,4кВ sheet; no cross-sheet write.
        self.assertEqual(statuses[('1, 12', 'Ограничитель перенапряжения OPN 2 35-150 ПСК')],
                         'count_enumeration_mismatch')
        vli_scope = [record for record in review['apparatus_ledger_bindings']
                     if record.get('sheet_hint') == 'ВЛ-0,4кВ']
        self.assertTrue(all(record['status'] != 'written' for record in vli_scope))
        # Source locators survive for every discovered link.
        for number in ('1', '14'):
            record = by_number[number]
            for cell in ('n_opor', 'mark', 'count'):
                self.assertIsNotNone(record['cell_bboxes'][cell]['bbox_px'])
        entities = {entity['entity_id']: entity for entity in facts['entities']}
        equipment = entities[f"equipment:{self.extracted['document']['sha256'][:12]}"
                             f":apparatus:apparatus:0:28:0:1"]
        self.assertEqual(equipment['status'], 'provisional')
        identifiers = {entry['kind']: entry['value'] for entry in equipment['identifiers']}
        self.assertEqual(identifiers['apparatus_ledger_support_number'], '1')
        self.assertEqual(identifiers['apparatus_ledger_group_label'], 'Одноцепные ВЛЗ-10кВ')
        self.assertEqual(identifiers['apparatus_ledger_mark'], 'РЛНД-1-10- IV /400 УХЛ1')
        # Re-running the apply on the same facts creates no duplicates.
        facts, bindings_again, review_again = apply_apparatus_ledger_equipment(
            self.extracted, facts, bindings, review, self.profile,
            apparatus=self.apparatus)
        rerun = [record for record in review_again['apparatus_ledger_bindings']
                 if record.get('support_number') in {'1', '14'}]
        self.assertEqual({record['status'] for record in rerun}, {'entity_already_present'})
        self.assertEqual(len(bindings_again['bindings']), len(bindings['bindings']))
        self.assertFalse(bindings['bindings'])
        self.assertEqual([f['normalized_value'] for f in facts['facts']
                          if f['field_key'] == 'equipment.quantity'], [1, 1])

    def test_same_page_and_voltage_do_not_prove_a_ledger_parent(self):
        """Even the real neighbouring support ledger is not a feeder crosswalk."""
        ledger = collect_support_ledger_tables(self.extracted)
        facts = build_structured_facts(self.extracted, [])
        bindings = {'bindings': [], 'row_entities': {SHEET: {}}}
        review = {'sheet': SHEET, 'rows': [], 'questions': []}
        facts, bindings, review = plan_ledger_support_rows(
            self.extracted, facts, bindings, review, self.profile, ledger=ledger)
        facts, bindings, review = apply_apparatus_ledger_equipment(
            self.extracted, facts, bindings, review, self.profile,
            apparatus=self.apparatus)
        by_number = {record.get('support_number'): record
                     for record in review['apparatus_ledger_bindings']}
        digest = self.extracted['document']['sha256'][:12]
        self.assertEqual(by_number['1']['parent_status'], 'parent_link_unproven_ledger_scope')
        self.assertIn(f'support:{digest}:ledger:1', by_number['1']['parent_candidates']['unproven_ledger_scope'])
        self.assertEqual(by_number['14']['parent_status'], 'parent_support_entity_absent')
        entities = {entity['entity_id']: entity for entity in facts['entities']}
        equipment = entities[by_number['1']['entity_id']]
        self.assertIsNone(equipment['parent_entity_id'])
        unresolved = [issue for issue in facts['review_issues']
                      if issue.get('code') == 'ENTITY_PARENT_UNRESOLVED']
        affected = {path for issue in unresolved for path in issue.get('affected_paths', [])}
        self.assertIn(f"/entities/{equipment['entity_id']}", affected)
        self.assertEqual(review['apparatus_ledger_parent_proofs'], [])


def _word(text, x0, y0, x1, y1):
    return {'text': text, 'bbox_pt': [float(x0), float(y0), float(x1), float(y1)]}


_NAMED_SECTION = 'Строящаяся ВЛЗ-10кВ «Северный»'


def _apparatus_fixture(rows, *, named=False):
    """A synthetic apparatus ledger in the real page-28 geometry.

    Each row is ``(number_tokens, mark, name, count)``; the word boxes mirror
    the committed drawing sheet so the tight designation/name column gap is
    exercised exactly like the real table.
    """
    words = [
        _word('Ведомость', 4367, 40, 4417, 53), _word('коммутационных', 4418, 40, 4493, 53),
        _word('и', 4493, 40, 4502, 53), _word('заземляющих', 4502, 40, 4562, 53),
        _word('аппаратов', 4562, 40, 4610, 53),
        _word('N', 4277, 79, 4286, 91), _word('опор', 4286, 79, 4310, 91),
        _word('Обозначение,', 4392, 78, 4450, 90),
        _word('лист', 4366, 92, 4391, 104), _word('типового', 4391, 92, 4436, 104),
        _word('проекта', 4436, 92, 4476, 104),
        _word('Наименование', 4568, 79, 4660, 91), _word('Кол.', 4725, 79, 4740, 91),
        _word('Одноцепные', 4438, 120, 4491, 132), _word('ВЛЗ-10кВ', 4493, 120, 4540, 132),
    ]
    if named:
        words[-2:] = [_word('Строящаяся', 4390, 120, 4457, 132),
                      _word('ВЛЗ-10кВ', 4458, 120, 4510, 132),
                      _word('«Северный»', 4511, 120, 4580, 132)]
    top = 150
    for numbers, mark, name, count in rows:
        x = 4284.0
        for token in numbers:
            width = 4.5 * len(token) + 1
            words.append(_word(token, x, top, x + width, top + 12))
            x += width + 0.5
        mark_width = 4.5 * len(mark) + 1
        words.append(_word(mark, 4363, top - 2, 4363 + mark_width, top + 10))
        nx = 4485.0
        for part in name.split(' '):
            width = 5.4 * len(part) + 1
            words.append(_word(part, nx, top - 2, nx + width, top + 10))
            nx += width + 1
        count_width = 4.5 * len(count) + 1
        words.append(_word(count, 4729, top, 4729 + count_width, top + 12))
        top += 44
    page = {'page': 1,
            'native_text': {'blocks': [{'text': ' '.join(word['text'] for word in words),
                                        'bbox_pt': [4200, 30, 4800, top + 20]}]},
            'render': {'dpi': 150}}
    if named:
        page['native_text']['blocks'][0] = {
            'text': ' '.join(w['text'] for w in words if w['bbox_pt'][1] >= 139),
            'bbox_pt': [4200, 139, 4800, top + 20]}
        page['native_text']['blocks'].append({'text': _NAMED_SECTION, 'bbox_pt': [4390, 120, 4580, 132]})
    extracted = {'schema_version': '1.0',
                 'document': {'path': 'fixture.pdf', 'sha256': 'ab' * 32, 'page_count': 1},
                 'pages': [page]}

    def reader(current_extracted, current_page):
        return list(words), None

    return extracted, reader


def _discovery_support_fact(entity, number):
    """A support drawing label created outside the ledger family."""
    proof = (Provenance('ab' * 32, 1, None, 'direct_text', 'pymupdf.words',
                        {'rule_id': 'fixture.discovery.v1'}, 150),)
    return _fact('support.drawing_label', entity,
                 Candidate(f'№{number}', f'№{number}', None, 'support_drawing_label',
                           'document_text', proof, None, None),
                 rule_id='fixture.discovery.v1')


class ApparatusRejectionTests(unittest.TestCase):
    """An apparatus row writes only through its own atomic proof."""

    def _run(self, rows, *, pre_entity=None, pre_bindings=(), rowless=False,
             cite_section=True, competing=False):
        extracted, reader = _apparatus_fixture(rows, named=True)
        profile = _load(PROFILE_PATH)
        apparatus = collect_apparatus_ledger_tables(extracted, words_reader=reader)
        facts = build_structured_facts(extracted, [])
        bindings = {'bindings': [], 'row_entities': {SHEET: {}}}
        review = {'sheet': SHEET, 'rows': [], 'questions': []}
        if cite_section:
            ref = 'p1:native_text:1'
            proof = Provenance('ab' * 32, 1, None, 'direct_text', 'pymupdf.words', {'evidence_id': ref}, 150)
            line = _fact('line.name', 'line:1', Candidate(_NAMED_SECTION, _NAMED_SECTION, None,
                         'line_name', 'document_text', (proof,), None, None), rule_id='fixture.discovery.v1')
            facts['facts'].append(line)
            bindings['bindings'].append({'fact_id': line['fact_id'], 'entity_id': 'line:1',
                'sheet': SHEET, 'cell': 'O4', 'row_role': 'line_header'})
            items = [{'field_key': 'line.name', 'raw_value': _NAMED_SECTION, 'evidence_refs': [ref]}]
            if competing:
                items.append({'field_key': 'line.name', 'raw_value': 'ВЛ-10кВ ф.13',
                              'evidence_refs': ['p1:native_text:0']})
            review['discovery'] = {'items': items}
        if pre_entity is not None:
            facts['facts'].append(_discovery_support_fact(pre_entity, '3'))
            if not rowless:
                bindings['row_entities'][SHEET]['13'] = pre_entity
        _refresh_entities(extracted, facts)
        bindings['bindings'].extend(pre_bindings)
        facts, bindings, review = apply_apparatus_ledger_equipment(
            extracted, facts, bindings, review, profile, apparatus=apparatus)
        bindings['bindings'] = [b for b in bindings['bindings'] if b['row_role'] != 'line_header']
        return apparatus, facts, bindings, review

    def test_singleton_without_line_scope_is_rowless(self):
        apparatus, facts, bindings, review = self._run(
            [(('3',), 'РЛНД-1-10', 'Разъединитель линейный', '1')], cite_section=False)
        self.assertEqual(len(apparatus['tables']), 1)
        self.assertIsNotNone(apparatus['tables'][0]['named_line_section'])
        record, = review['apparatus_ledger_bindings']
        self.assertEqual(record['status'], 'apparatus_line_scope_unproven')
        self.assertIsNone(record['row'])
        self.assertEqual(bindings['bindings'], [])
        entity, = [e for e in facts['entities'] if e['entity_id'] == record['entity_id']]
        self.assertIsNone(entity['parent_entity_id'])
        quantity, = [f for f in facts['facts'] if f['field_key'] == 'equipment.quantity']
        self.assertEqual(quantity['normalized_value'], 1)
        self.assertTrue(quantity['derivation_id'])
        self.assertTrue(review['questions'])

    def test_incompatible_line_proposal_vetoes_otherwise_proven_scope(self):
        _, _, bindings, review = self._run(
            [(('3',), 'РЛНД-1-10', 'Разъединитель линейный', '1')], competing=True)
        self.assertFalse(bindings['bindings'])
        self.assertEqual(review['apparatus_ledger_bindings'][0]['status'], 'apparatus_line_scope_unproven')

    def test_count_mismatch_row_is_not_written(self):
        apparatus, facts, bindings, review = self._run(
            [(('3,', '4,'), 'ОПН-10/12/10/650', 'Ограничитель перенапряжения', '1')])
        self.assertEqual(apparatus['tables'][0]['rows'][0]['enumeration_status'],
                         'count_enumeration_mismatch')
        self.assertEqual([f for f in facts['facts'] if f['field_key'] == 'equipment.mark'], [])
        self.assertEqual(bindings['bindings'], [])
        record = review['apparatus_ledger_bindings'][0]
        self.assertEqual(record['status'], 'count_enumeration_mismatch')
        self.assertEqual(record['page'], 1)

    def test_range_row_is_recorded_without_expansion(self):
        apparatus, facts, bindings, review = self._run(
            [(('1-14',), 'РЛНД-1-10', 'Разъединитель линейный', '14')])
        self.assertEqual(apparatus['tables'][0]['rows'][0]['number_ranges'], ['1-14'])
        self.assertEqual([f for f in facts['facts'] if f['field_key'].startswith('equipment.')],
                         [])
        self.assertEqual(review['apparatus_ledger_bindings'][0]['status'],
                         'enumeration_range_not_expanded')

    def test_bare_number_support_entity_is_not_merged(self):
        entity = 'support:abababababab:local:3'
        apparatus, facts, bindings, review = self._run(
            [(('3,',), 'РЛНД-1-10', 'Разъединитель линейный', '1')], pre_entity=entity)
        written = [record for record in review['apparatus_ledger_bindings']
                   if record.get('status') == 'written']
        self.assertEqual(len(written), 1)
        record = written[0]
        # The discovery-style support row 13 shares only the local number «3»:
        # the merge is refused, the equipment stays isolated and the question
        # surfaces the unproven link instead of silently joining rows.
        self.assertEqual(record['parent_status'], 'parent_link_unproven_bare_number')
        self.assertIsNone(record.get('parent_entity_id'))
        self.assertEqual(record['parent_candidates']['rejected_bare_number'], [entity])
        self.assertEqual(record['row'], 6)
        equipment_entities = {e['entity_id']: e for e in facts['entities']
                              if e['entity_type'] == 'equipment'}
        equipment = next(iter(equipment_entities.values()))
        self.assertIsNone(equipment['parent_entity_id'])
        self.assertTrue(review['questions'])
        self.assertIn(record['entity_id'], review['questions'][0]['entity_id'])
        touched = {binding['cell'] for binding in bindings['bindings']}
        self.assertNotIn('N13', touched)
        self.assertNotIn('P13', touched)
        self.assertNotIn('Q13', touched)
        self.assertEqual(touched, {'N6', 'O6', 'P6', 'Q6'})

    def test_occupied_equipment_slot_is_never_overwritten(self):
        foreign = {'fact_id': 'foreign:1', 'entity_id': 'support:abababababab:local:9',
                   'sheet': SHEET, 'cell': 'N6', 'row': 6, 'row_role': 'support',
                   'semantic_header_path': 'Характеристики строящегося/реконструируемого объекта / Объект'}
        apparatus, facts, bindings, review = self._run(
            [(('3,',), 'РЛНД-1-10', 'Разъединитель линейный', '1'),
             (('4,',), 'РЛНД-1-10', 'Разъединитель линейный', '1')],
            pre_bindings=[foreign])
        records = {record.get('support_number'): record
                   for record in review['apparatus_ledger_bindings']}
        written = {number: record for number, record in records.items()
                   if record.get('status') == 'written'}
        self.assertEqual(written['3']['row'], 12)
        self.assertEqual(records['4']['status'], 'cell_occupied')
        mine = {binding['cell'] for binding in bindings['bindings']
                if binding.get('fact_id') != 'foreign:1'}
        self.assertEqual(mine, {'N12', 'O12', 'P12', 'Q12'})

    def test_row_capacity_is_reported_without_inventing_rows(self):
        apparatus, facts, bindings, review = self._run(
            [(('3,',), 'РЛНД-1-10', 'Разъединитель линейный', '1'),
             (('4,',), 'РЛНД-1-10', 'Разъединитель линейный', '1'),
             (('5,',), 'РЛНД-1-10', 'Разъединитель линейный', '1')])
        statuses = {record.get('support_number'): record.get('status')
                    for record in review['apparatus_ledger_bindings']}
        self.assertEqual(statuses['3'], 'written')
        self.assertEqual(statuses['4'], 'written')
        self.assertEqual(statuses['5'], 'ROW_CAPACITY_EXCEEDED')
        self.assertEqual(len(bindings['row_entities'][SHEET]), 2)
        overflow = next(r for r in review['apparatus_ledger_bindings'] if r['support_number'] == '5')
        self.assertIsNone(overflow['row'])
        entity_id = overflow['entity_id']
        self.assertNotIn(entity_id, bindings['row_entities'][SHEET].values())
        self.assertNotIn(entity_id, {b['entity_id'] for b in bindings['bindings']})
        quantity = next(f for f in facts['facts'] if f['entity_id'] == entity_id
                        and f['field_key'] == 'equipment.quantity')
        self.assertEqual(quantity['normalized_value'], 1)
        self.assertEqual({p['config']['cell_role'] for p in quantity['provenance']},
                         {'n_opor', 'name', 'mark', 'count'})
        self.assertTrue(all(p['bbox_px'] and p['config']['native_block_indices']
                            for p in quantity['provenance']))

    def test_each_physical_row_at_one_support_has_its_own_equipment(self):
        _, facts, bindings, review = self._run([
            (('3,',), 'РЛНД-1-10', 'Разъединитель линейный', '1'),
            (('3,',), 'ОПН-10/12/10/650', 'Ограничитель перенапряжения', '1'),
            (('3,',), 'ОПН-10/12/10/650', 'Ограничитель перенапряжения', '1'),
        ])
        records = review['apparatus_ledger_bindings']
        self.assertEqual([r['status'] for r in records],
                         ['written', 'written', 'ROW_CAPACITY_EXCEEDED'])
        self.assertEqual(len({r['entity_id'] for r in records}), 3)
        self.assertEqual(len({d['derivation_id'] for d in facts['derivations']}), 3)
        self.assertEqual(len(bindings['row_entities'][SHEET]), 2)

    def test_rowless_support_is_found_but_not_linked_by_number(self):
        support = 'support:abababababab:local:3'
        _, facts, bindings, review = self._run(
            [(('3,',), 'РЛНД-1-10', 'Разъединитель линейный', '1')],
            pre_entity=support, rowless=True)
        record = review['apparatus_ledger_bindings'][0]
        self.assertEqual(record['parent_status'], 'parent_link_unproven_bare_number')
        self.assertEqual(record['parent_candidates']['rejected_bare_number'], [support])
        self.assertNotIn(support, bindings['row_entities'][SHEET].values())
        equipment = next(e for e in facts['entities'] if e['entity_id'] == record['entity_id'])
        self.assertIsNone(equipment['parent_entity_id'])

    def test_repeated_voltage_group_stays_separate_and_off_primary_sheet(self):
        from copy import deepcopy
        extracted, reader = _apparatus_fixture([
            (('3,',), 'РЛНД-1-10', 'Разъединитель линейный', '1')])
        apparatus = collect_apparatus_ledger_tables(extracted, words_reader=reader)
        second = deepcopy(apparatus['tables'][0])
        second['table_id'] = second['rows'][0]['table_id'] = 'apparatus:1:1'
        apparatus['tables'].append(second)
        apparatus['rows'].extend(second['rows'])
        facts, bindings, review = apply_apparatus_ledger_equipment(
            extracted, build_structured_facts(extracted, []),
            {'bindings': [], 'row_entities': {SHEET: {}}}, {'sheet': SHEET},
            _load(PROFILE_PATH), apparatus=apparatus)
        records = review['apparatus_ledger_bindings']
        self.assertEqual([r['status'] for r in records], ['apparatus_table_scope_ambiguous'] * 2)
        self.assertEqual(len({r['entity_id'] for r in records}), 2)
        self.assertEqual(bindings['bindings'], [])
        self.assertTrue(all(e['parent_entity_id'] is None for e in facts['entities']
                            if e['entity_type'] == 'equipment'))

    def test_existing_parent_and_proofs_survive_empty_and_nonempty_runs(self):
        extracted, reader = _apparatus_fixture([
            (('3,',), 'РЛНД-1-10', 'Разъединитель линейный', '1')])
        apparatus = collect_apparatus_ledger_tables(extracted, words_reader=reader)
        facts = build_structured_facts(extracted, [])
        support = 'support:abababababab:local:3'
        line_fact = _fact('line.name', 'line:1',
                          Candidate('ВЛ-10', 'ВЛ-10', None, 'line_name', 'document_text',
                                    (Provenance('ab' * 32, 1, None, 'direct_text', 'fixture', {}, 150),),
                                    None, None), rule_id='fixture.discovery.v1')
        facts['facts'].extend([line_fact, _discovery_support_fact(support, '3')])
        _refresh_entities(extracted, facts)
        parent = next(e for e in facts['entities'] if e['entity_id'] == support)
        parent['parent_entity_id'] = 'line:1'
        facts['review_issues'].clear()
        proof = [{'entity_id': 'equipment:previous', 'parent_entity_id': support}]
        for current in ({'tables': [], 'rows': []}, apparatus):
            result, _, review = apply_apparatus_ledger_equipment(
                extracted, facts, {'bindings': [], 'row_entities': {SHEET: {}}},
                {'sheet': SHEET, 'apparatus_ledger_parent_proofs': proof},
                _load(PROFILE_PATH), apparatus=current)
            self.assertEqual(next(e for e in result['entities'] if e['entity_id'] == support), parent)
            self.assertEqual(review['apparatus_ledger_parent_proofs'], proof)
            if not current['rows']:
                self.assertEqual(result, facts)
