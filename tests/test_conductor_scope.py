"""Source-scope review for conductor.mark proposals from type-material tables."""
import copy

import pytest

from ai36_pdf.completion import prepare_completion
from ai36_pdf.conductor_scope import EXCLUSION_REASON, UNPROVEN_REASON, main_conductor_admission
from ai36_pdf.conductor_scope import review_conductor_scope as review_scope
from ai36_pdf.support_identity import LineWriteGuard
from test_generic_completion import inputs

TYPE_MARK = 'СИП-4 4х16'
MAIN_MARK = 'СИП 2А 3х50+1х54,6'


def review_conductor_scope(proposals, records, rows):
    kept, excluded, _ = review_scope(proposals, records, rows, LineWriteGuard(records, ()))
    return kept, excluded


def _record(block, page=48, source='native_text', text=TYPE_MARK):
    return {'evidence_id': f'p{page}:{source}:{block}', 'page': page, 'source': source,
            'block_index': block, 'text': text, 'bbox_px': [1.0, 2.0, 30.0, 40.0]}


def _row(block, *, mark=TYPE_MARK, scope='support_type', page=48,
         item_kind='specification_row', source='native_text'):
    return {'page': page, 'evidence_source': source, 'item_kind': item_kind,
            'scope': scope, 'mark_raw': mark, 'native_block_indices': [block]}


def _proposal(mark, refs):
    return {'entity_type': 'line', 'entity_label': None, 'existing': 'unknown',
            'field_key': 'conductor.mark', 'raw_value': mark, 'unit': None,
            'evidence_refs': refs}


def test_only_type_material_row_is_excluded_with_literal_evidence_kept():
    record = _record(8)
    row = _row(8)
    kept, excluded = review_conductor_scope([(_proposal(TYPE_MARK, [record['evidence_id']]), None)],
                                            {record['evidence_id']: record}, [row])
    assert kept == []
    assert excluded == [{'field_key': 'conductor.mark',
                         'item': _proposal(TYPE_MARK, [record['evidence_id']]),
                         'reason': EXCLUSION_REASON,
                         'evidence': [{'evidence_id': record['evidence_id'], 'page': 48,
                                       'source': 'native_text', 'block_index': 8,
                                       'text': TYPE_MARK, 'bbox_px': [1.0, 2.0, 30.0, 40.0],
                                       'logical_rows': [{'page': 48, 'scope': 'support_type',
                                                         'item_kind': 'specification_row',
                                                         'mark_raw': TYPE_MARK,
                                                         'native_block_indices': [8]}]}]}]


def test_same_page_unrelated_row_cannot_authorise_exclusion():
    record = _record(8)
    unrelated = _row(8, scope='project_total')
    lookalike = _row(9)
    kept, excluded = review_conductor_scope([(_proposal(TYPE_MARK, [record['evidence_id']]), None)],
                                            {record['evidence_id']: record}, [unrelated, lookalike])
    assert not kept and excluded[0]['reason'] == UNPROVEN_REASON


def test_whole_token_identity_is_not_substring_matching():
    record = _record(8)
    for row_mark in ('СИП-4 4х160', 'СИП-4 4х1', 'СИП-4 4х16 (тип)'):
        kept, excluded = review_conductor_scope(
            [(_proposal(TYPE_MARK, [record['evidence_id']]), None)],
            {record['evidence_id']: record}, [_row(8, mark=row_mark)])
        assert not kept and excluded[0]['reason'] == UNPROVEN_REASON, row_mark


def test_whole_token_identity_ignores_case_and_whitespace_only():
    record = _record(8)
    kept, excluded = review_conductor_scope(
        [(_proposal(TYPE_MARK, [record['evidence_id']]), None)],
        {record['evidence_id']: record}, [_row(8, mark='сип-4   4Х16')])
    assert kept == [] and len(excluded) == 1


def test_mixed_or_non_material_evidence_stays_ambiguous():
    type_record = _record(8)
    main_record = _record(4, page=4, text=MAIN_MARK)
    type_row = _row(8)
    main_row = _row(4, mark=MAIN_MARK, scope='project_total')
    item = _proposal(TYPE_MARK, [type_record['evidence_id'], main_record['evidence_id']])
    kept, excluded = review_conductor_scope(
        [(item, None)], {r['evidence_id']: r for r in (type_record, main_record)},
        [type_row, main_row])
    assert not kept and excluded[0]['reason'] == UNPROVEN_REASON
    ocr_record = _record(6, page=20, source='ocr', text=TYPE_MARK)
    kept, excluded = review_conductor_scope(
        [(_proposal(TYPE_MARK, [ocr_record['evidence_id']]), None)],
        {ocr_record['evidence_id']: ocr_record}, [_row(6, page=20, source='ocr')])
    assert not kept and excluded[0]['reason'] == UNPROVEN_REASON


def test_reviewer_correction_does_not_bypass_proof_and_stays_in_audit():
    record = _record(8)
    item = _proposal(TYPE_MARK, [record['evidence_id']])
    correction = {'item': item, 'reason': 'reviewed citation'}
    kept, excluded = review_conductor_scope([(item, correction)],
                                            {record['evidence_id']: record}, [_row(8)])
    assert not kept and excluded[0]['reason'] == EXCLUSION_REASON
    assert excluded[0]['correction'] == correction


@pytest.mark.parametrize('suffix', ['', '0', '+1х16', ' + 1х16'])
def test_7161756_p40_visual_transcription_requires_whole_mark(suffix):
    # Literal local reading of the PDF crop, not a substitution in saved OCR.
    mark = 'СИП-2 3х25+1х54,6'
    record = _record(10, page=40, source='visual_review', text=(
        'Строительство участка ВЛ 0,4 кВ с реконструкцией ВЛ 0,4 кВ Л.1 КТП–7070 от\n'
        'оп.44 до участка заявителя проводом марки (' + mark + suffix + ') протяженостью L=28м.'))
    records = {record['evidence_id']: record}
    reason, _, proof = main_conductor_admission(_proposal(mark, list(records)), records, [],
                                               LineWriteGuard(records, ()))
    if suffix:
        assert reason == UNPROVEN_REASON and proof is None
    else:
        assert reason is None and proof and proof['role'] == 'line_construction_clause'


def _add_type_material_page(doc):
    blocks = [
        {'text': 'Даны материалы для стойки опоры', 'bbox_pt': [20, 20, 300, 30]},
        {'text': 'Спецификация материалов', 'bbox_pt': [20, 40, 300, 50]},
        {'text': 'Поз', 'bbox_pt': [20, 52, 40, 62]},
        {'text': 'Обозначение\nНаименование', 'bbox_pt': [20, 52, 200, 62]},
        {'text': 'Ед. изм.', 'bbox_pt': [205, 52, 235, 62]},
        {'text': 'Кол-во', 'bbox_pt': [240, 52, 270, 62]},
        {'text': 'Масса ед. кг', 'bbox_pt': [275, 52, 320, 62]},
        {'text': 'Примечание', 'bbox_pt': [325, 52, 380, 62]},
        {'text': '1\nСИП-4 4х16\nПровод самонесущий изолированный\n'
                 'для монтажа на опоре\nм\n120\n7161756',
         'bbox_pt': [20, 70, 380, 120]},
    ]
    number = len(doc['pages']) + 1
    doc['pages'].append({'page': number, 'render': {'dpi': 144},
                         'native_text': {'status': 'usable', 'blocks': blocks}})
    doc['document']['page_count'] = number
    return f'p{number}:native_text:{len(blocks) - 1}'


def _refresh_artifact(doc, artifact):
    from ai36_pdf.discovery import records_for_discovery
    from ai36_pdf.llm_batch import _digest
    artifact['extracted_sha256'] = _digest(doc)
    artifact['covered_evidence_ids'] = [r['evidence_id'] for r in records_for_discovery(doc)]
    return artifact


def test_public_path_type_wire_does_not_conflict_with_main_conductor():
    doc, metadata, profile, artifact = inputs()
    type_ref = _add_type_material_page(doc)
    artifact['items'].extend([
        _proposal(MAIN_MARK, ['p4:native_text:8']),
        _proposal(TYPE_MARK, [type_ref]),
    ])
    _refresh_artifact(doc, artifact)
    facts, _, review = prepare_completion(doc, metadata, profile, sheet='ВЛ-0,4кВ', discovery=artifact)
    fact = next(f for f in facts['facts'] if f['field_key'] == 'conductor.mark')
    assert fact['status'] == 'present' and fact['raw_value'] == MAIN_MARK
    assert [c['raw_value'] for c in fact['candidates']] == [MAIN_MARK]
    scope = review['conductor_scope_review']
    assert scope['excluded'][0]['reason'] == EXCLUSION_REASON
    assert scope['excluded'][0]['evidence'][0]['evidence_id'] == type_ref
    assert scope['excluded'][0]['evidence'][0]['logical_rows'][0]['scope'] == 'support_type'
    # Logical rows and the original discovery item remain in the report.
    assert any(r.get('mark_raw') == TYPE_MARK for r in review['logical_engineering_rows'])
    assert any(i.get('raw_value') == TYPE_MARK for i in review['discovery']['items'])


def test_public_path_two_main_variants_still_conflict():
    doc, metadata, profile, artifact = inputs()
    page = next(p for p in doc['pages'] if p['page'] == 25)
    page['ocr']['blocks'][9]['text'] = 'Строительство участка ВЛ 0,4 кВ проводом СИП-2 3x50+54,6'
    artifact['items'].extend([
        _proposal(MAIN_MARK, ['p4:native_text:8']),
        _proposal('СИП-2 3x50+54,6', ['p25:ocr:9']),
    ])
    _refresh_artifact(doc, artifact)
    facts, _, review = prepare_completion(doc, metadata, profile, sheet='ВЛ-0,4кВ', discovery=artifact)
    fact = next(f for f in facts['facts'] if f['field_key'] == 'conductor.mark')
    assert fact['status'] == 'conflict'
    assert {c['raw_value'] for c in fact['candidates']} == {MAIN_MARK, 'СИП-2 3x50+54,6'}
    assert review['conductor_scope_review']['excluded'] == []
