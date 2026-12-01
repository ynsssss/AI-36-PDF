from copy import deepcopy

import pytest

from ai36_pdf.llm_adjudication import (
    PacketError,
    build_packets,
    collect_cases,
    collect_fact_cases,
    validate_decision,
)


def _candidate(value, unit, raw, ref, page, note=None):
    return {'value': value, 'unit': unit, 'raw': raw, 'refs': [ref],
            'page': page, 'note': note}


def _case(kind, field, candidates, sources, **extra):
    case = {'case_id': extra.pop('case_id', kind), 'kind': kind, 'field': field,
            'question': extra.pop('question', '?'), 'candidates': candidates,
            'sources': sources}
    case.update(extra)
    return case


def _hv_length():
    """0,700 km in the assignment vs 0,649 km in the working drawing."""
    sources = {
        'p8:native_text:8': 'ориентировочной протяженностью 0,700 км',
        'p15:native_text:11': 'ВЛЗ-10кВ от оп.61 ф.13 ПС Каратун L=0.649м проводом СИП-3 1х50',
    }
    candidates = [
        _candidate(0.700, 'км', 'ориентировочной протяженностью 0,700 км',
                   'p8:native_text:8', 8, 'задание'),
        _candidate(0.649, 'км', 'L=0.649м', 'p15:native_text:11', 15, 'рабочий чертёж'),
    ]
    return _case('conflict', 'length.route_km', candidates, sources,
                 case_id='hv-length', owner='ВЛ 10 кВ ф.13', sheet='ВЛ-6-10кВ')


def _lv_length():
    """0,300 km in the assignment vs 0,295 km in the working drawing."""
    sources = {
        'p8:native_text:8': 'ориентировочной протяженностью 0,300 км',
        'p13:native_text:12': 'строительство ВЛ 0,4 кВ ориентировочной протяженностью 0,295 км',
    }
    candidates = [
        _candidate(0.300, 'км', 'ориентировочной протяженностью 0,300 км',
                   'p8:native_text:8', 8, 'задание'),
        _candidate(0.295, 'км', 'ориентировочной протяженностью 0,295 км',
                   'p13:native_text:12', 13, 'рабочий чертёж'),
    ]
    return _case('conflict', 'length.route_km', candidates, sources,
                 case_id='lv-length', owner='ВЛ 0,4 кВ Л.1', sheet='ВЛ-0,4кВ')


def _lv_mark():
    """Page 13 states 3x50+1x54,6; pages 14/28/38/42 add +1x16.

    This is a difference, not a repair: page 13 is complete as printed, it just
    names a different mark. The text layer of page 13 contains a damaged glyph.
    """
    sources = {
        'p13:native_text:30': '14\n Провод СИП-2 3ģ50+1 ģ54,6\nм.\n295\n',
        'p14:native_text:17': 'строительство воздушной линии 0.4кВ выполняется проводом '
                              'СИП-2 3х50+1х54,6+1х16 протяженностью L=295м',
        'p28:native_text:94': 'Подвес провода СИП-2 3х50+1х54,6+1х16мм 2РУ-0.4кВ',
    }
    candidates = [
        _candidate('СИП-2 3ģ50+1 ģ54,6', None, 'СИП-2 3ģ50+1 ģ54,6',
                   'p13:native_text:30', 13, 'ТЭП, строка 14'),
        _candidate('СИП-2 3х50+1х54,6+1х16', None, 'СИП-2 3х50+1х54,6+1х16',
                   'p14:native_text:17', 14, 'рабочая документация'),
    ]
    return _case('difference', 'conductor.mark', candidates, sources,
                 case_id='lv-mark', owner='ВЛИ-0,4кВ Л.1', sheet='ВЛ-0,4кВ')


def _duplicate_route():
    sources = {
        'p8:native_text:8': 'от существующей опоры №62 ВЛ 10 кВ ф.13 ПС Каратун '
                            'до проектируемой СТП ориентировочной протяженностью 0,700 км',
        'p13:native_text:11': 'Строительство отп. ВЛ 10 кВ до проектируемой СТП №162 '
                              'ориентировочной протяженностью 0,649 км',
    }
    candidates = [
        _candidate('route:unnumbered', None,
                   'до проектируемой СТП ориентировочной протяженностью 0,700 км',
                   'p8:native_text:8', 8, 'задание, оп.62'),
        _candidate('route:162', None,
                   'до проектируемой СТП №162 ориентировочной протяженностью 0,649 км',
                   'p13:native_text:11', 13, 'рабочий чертёж, оп.61'),
    ]
    return _case('duplicate', 'route.identity', candidates, sources,
                 case_id='hv-duplicate', owner='ф.13')


def test_build_packets_assigns_ids_refs_and_allowed_relations():
    packet, = build_packets([_hv_length()])
    assert packet['field'] == 'length.route_km'
    assert packet['sheet'] == 'ВЛ-6-10кВ'
    assert [c['id'] for c in packet['candidates']] == ['c1', 'c2']
    assert packet['refs'] == ['p8:native_text:8', 'p15:native_text:11']
    assert packet['id'].startswith('pkt-')
    assert packet['allowed_relations'] == ['choose', 'refined', 'different', 'unresolved']


def test_build_packets_is_deterministic_and_does_not_mutate_input():
    case = _hv_length()
    before = deepcopy(case)
    first, = build_packets([case])
    second, = build_packets([case])
    assert first['id'] == second['id']
    assert case == before


def test_build_packets_rejects_unsafe_cases():
    one = _hv_length()
    one['candidates'] = one['candidates'][:1]
    with pytest.raises(PacketError):
        build_packets([one])
    no_ref = _hv_length()
    no_ref['candidates'][0]['refs'] = []
    with pytest.raises(PacketError):
        build_packets([no_ref])
    with pytest.raises(PacketError):
        build_packets([_case('unknown', 'length.route_km',
                             _hv_length()['candidates'], {})])


def test_choose_accepts_a_candidate_quote_and_returns_a_fact():
    packet, = build_packets([_hv_length()])
    result = validate_decision(packet, {
        'relation': 'choose', 'chosen': 'c2', 'value': 0.649, 'unit': 'км',
        'evidence_refs': ['p15:native_text:11'],
        'reason': 'Рабочий чертёж уточняет ориентировочную длину задания.',
        'confidence': 'high'})
    assert result['status'] == 'accepted'
    assert result['relation'] == 'choose'
    assert result['fact'] == {
        'field': 'length.route_km', 'value': 0.649, 'unit': 'км',
        'raw': 'L=0.649м', 'refs': ['p15:native_text:11'], 'page': 15,
        'packet_id': packet['id'], 'candidate_id': 'c2', 'relation': 'choose',
        'reason': 'Рабочий чертёж уточняет ориентировочную длину задания.',
        'confidence': 'high'}


def test_choose_rejects_a_quote_that_does_not_contain_the_value():
    case = _hv_length()
    # The same candidate can be cited from more than one block; only one of
    # them may actually contain the reading.
    case['candidates'][1]['refs'] = ['p15:native_text:11', 'p8:native_text:8']
    packet, = build_packets([case])
    result = validate_decision(packet, {
        'relation': 'choose', 'chosen': 'c2', 'value': 0.649,
        'evidence_refs': ['p8:native_text:8'],
        'reason': 'Выбрано точное значение.', 'confidence': 'high'})
    assert result['status'] == 'rejected'
    assert 'Цитата не содержит выбранного значения.' in result['reasons']


def test_choose_rejects_a_value_outside_the_candidate():
    packet, = build_packets([_hv_length()])
    result = validate_decision(packet, {
        'relation': 'choose', 'chosen': 'c2', 'value': 0.700,
        'evidence_refs': ['p15:native_text:11'],
        'reason': 'Выбрано точное значение.', 'confidence': 'high'})
    assert result['status'] == 'rejected'
    assert 'Значение не совпадает с выбранным вариантом.' in result['reasons']


def test_decision_rejects_an_unknown_reference():
    packet, = build_packets([_hv_length()])
    result = validate_decision(packet, {
        'relation': 'choose', 'chosen': 'c2', 'value': 0.649,
        'evidence_refs': ['p99:native_text:1'],
        'reason': 'Выбрано точное значение.', 'confidence': 'high'})
    assert result['status'] == 'rejected'
    assert any('отсутствуют в пакете' in reason for reason in result['reasons'])


def test_different_needs_two_known_candidates_and_yields_no_fact():
    packet, = build_packets([_duplicate_route()])
    accepted = validate_decision(packet, {
        'relation': 'different', 'candidate_ids': ['c1', 'c2'],
        'evidence_refs': ['p8:native_text:8', 'p13:native_text:11'],
        'reason': 'Разные опоры начала и разные проектируемые ТП.',
        'confidence': 'medium'})
    assert accepted['status'] == 'accepted'
    assert accepted['relation'] == 'different'
    assert accepted['fact'] is None
    rejected = validate_decision(packet, {
        'relation': 'different', 'candidate_ids': ['c1'],
        'evidence_refs': ['p8:native_text:8'],
        'reason': 'Один участок.', 'confidence': 'medium'})
    assert rejected['status'] == 'rejected'


def test_unresolved_is_valid_and_produces_no_fact():
    packet, = build_packets([_hv_length()])
    result = validate_decision(packet, {
        'relation': 'unresolved', 'evidence_refs': ['p8:native_text:8'],
        'reason': 'Источники расходятся, нужна сверка с чертежом.',
        'confidence': 'low'})
    assert result['status'] == 'unresolved'
    assert result['fact'] is None


def test_difference_packet_does_not_allow_refined():
    packet, = build_packets([_lv_mark()])
    result = validate_decision(packet, {
        'relation': 'refined', 'chosen': 'c2', 'value': 'СИП-2 3х50+1х54,6+1х16',
        'evidence_refs': ['p14:native_text:17'],
        'reason': 'Уточнение марки.', 'confidence': 'high'})
    assert result['status'] == 'rejected'
    assert any('Недопустимое отношение' in reason for reason in result['reasons'])


def test_lv_mark_is_two_different_readings_not_a_repair():
    packet, = build_packets([_lv_mark()])
    assert [c['value'] for c in packet['candidates']] == [
        'СИП-2 3ģ50+1 ģ54,6', 'СИП-2 3х50+1х54,6+1х16']
    result = validate_decision(packet, {
        'relation': 'different', 'candidate_ids': ['c1', 'c2'],
        'evidence_refs': ['p13:native_text:30', 'p14:native_text:17'],
        'reason': 'В ТЭП и в рабочей документации указаны разные марки.',
        'confidence': 'high'})
    assert result['status'] == 'accepted'
    assert result['fact'] is None


def test_lv_mark_rejects_a_choice_quoted_from_the_other_page():
    packet, = build_packets([_lv_mark()])
    result = validate_decision(packet, {
        'relation': 'choose', 'chosen': 'c2', 'value': 'СИП-2 3х50+1х54,6+1х16',
        'evidence_refs': ['p13:native_text:30'],
        'reason': 'Полная марка.', 'confidence': 'high'})
    assert result['status'] == 'rejected'
    assert 'Ссылки не подтверждают выбранный вариант.' in result['reasons']


def test_collect_cases_uses_one_fragment_per_ref():
    notes = [{
        'owner': 'ВЛ 0,4 кВ Л.1',
        'reason': 'Разные источники указывают разную протяжённость участка; значение не присвоено.',
        'text': 'ориентировочной протяженностью 0,300 км; ориентировочной протяженностью 0,295 км',
        'refs': ['p8:native_text:8', 'p13:native_text:12']}]
    index = {'p8:native_text:8': {'text': 'ориентировочной протяженностью 0,300 км'},
             'p13:native_text:12': {'text': 'ориентировочной протяженностью 0,295 км'}}
    case, = collect_cases(notes, index)
    assert case['kind'] == 'conflict'
    assert case['field'] == 'length.route_km'
    assert [c['value'] for c in case['candidates']] == [0.300, 0.295]
    assert case['sources']['p13:native_text:12'].endswith('0,295 км')


def test_collect_cases_keeps_all_refs_of_an_assembled_reading():
    notes = [{
        'owner': 'Строительство ВЛ 0,4 кВ Л2 от КТП-601 до участка заявителя',
        'reason': 'Разные источники указывают разную протяжённость участка; значение не присвоено.',
        'text': '0.040 км; ориентировочной протяжённостью 0,045 км',
        'refs': ['p13:ocr:15', 'p13:ocr:16', 'p13:ocr:17', 'p13:ocr:18',
                 'p6:native_text:8', 'p7:native_text:4'],
        'readings': [
            {'raw': '0.040 км', 'refs': ['p13:ocr:15', 'p13:ocr:16',
                                         'p13:ocr:17', 'p13:ocr:18']},
            {'raw': 'ориентировочной протяжённостью 0,045 км',
             'refs': ['p6:native_text:8', 'p7:native_text:4']},
        ]}]
    index = {
        'p13:ocr:15': {'text': 'Строительство отпаечной ВЛ 0,4 кВ ...'},
        'p13:ocr:17': {'text': 'длиной 0.040 км ... do'},
        'p6:native_text:8': {'text': 'ориентировочной протяжённостью 0,045 км'},
        'p7:native_text:4': {'text': 'ориентировочной протяжённостью 0,045 км'},
    }
    case, = collect_cases(notes, index)
    assert case['kind'] == 'conflict'
    assert [c['value'] for c in case['candidates']] == [0.040, 0.045]
    assert [len(c['refs']) for c in case['candidates']] == [4, 2]
    assert set(case['sources']) == set(index)


def test_collect_cases_skips_notes_without_paired_readings():
    notes = [{'owner': 'ВЛ 10 кВ', 'reason': 'Протяжённость указана как ориентировочная; '
                                             'точное значение не присвоено.',
              'text': 'ориентировочной протяженностью 0,700 км',
              'refs': ['p8:native_text:8']}]
    assert collect_cases(notes, {}) == []


def test_collect_cases_infers_a_mark_difference_from_its_readings():
    # The note reason mentions a duplicate feeder, but both readings are marks.
    notes = [{
        'owner': 'ВЛ 0,4 кВ Л.1',
        'reason': 'Есть именованный и безымянный конец одного фидера; '
                  'разные чтения сохранены без присвоения участкам.',
        'text': 'СИП 3х50; СИП 3х50+1х54,6+1х16',
        'refs': ['p8:native_text:8', 'p13:native_text:12']}]
    index = {'p8:native_text:8': {'text': 'СИП 3х50 мм2'},
             'p13:native_text:12': {'text': 'СИП 3х50+1х54,6+1х16мм2'}}
    case, = collect_cases(notes, index)
    assert case['kind'] == 'difference'
    assert case['field'] == 'conductor.mark'
    assert [c['value'] for c in case['candidates']] == [
        'СИП 3х50', 'СИП 3х50+1х54,6+1х16']


def test_collect_cases_keeps_an_explicit_duplicate_note():
    notes = [{
        'owner': 'ф.13',
        'reason': 'Есть именованный и безымянный конец одного фидера; '
                  'разные чтения сохранены без присвоения участкам.',
        'text': 'до проектируемой СТП; до проектируемой СТП №162',
        'refs': ['p8:native_text:8', 'p13:native_text:11']}]
    case, = collect_cases(notes, {})
    assert case['kind'] == 'duplicate'
    assert case['field'] == 'route.identity'


def test_collect_fact_cases_pairs_a_withheld_mark_with_clean_longer_readings():
    facts = [{
        'role': 'conductor.mark',
        'value': 'СИП-2 3ģ50+1 ģ54,6',
        'raw': '14\n Провод СИП-2 3ģ50+1 ģ54,6\nм.\n295',
        'refs': ['p13:native_text:30'],
        'owner': 'ВЛИ-0,4кВ',
        'owner_id': 'local:p13:conductor',
        'sheet': 'ВЛ-0,4кВ',
        'withheld_reason': 'В текстовом слое повреждён символ марки.'}]
    index = {
        'p13:native_text:30': {'method': 'native_text',
                               'text': '14\n Провод СИП-2 3ģ50+1 ģ54,6\nм.\n295'},
        'p14:native_text:17': {'method': 'native_text',
                               'text': 'выполняется проводом СИП-2 3х50+1х54,6+1х16'},
        'p28:native_text:94': {'method': 'native_text',
                               'text': 'Подвес провода СИП-2 3х50+1х54,6+1х16мм 2РУ-0.4кВ'},
    }
    case, = collect_fact_cases(facts, index)
    assert case['kind'] == 'difference'
    assert case['field'] == 'conductor.mark'
    assert [c['value'] for c in case['candidates']] == [
        'СИП-2 3ģ50+1 ģ54,6', 'СИП-2 3х50+1х54,6+1х16']
    assert case['candidates'][1]['page'] == 14
    assert 'p28:native_text:94' in case['candidates'][1]['refs']
    packet, = build_packets([case])
    result = validate_decision(packet, {
        'relation': 'refined', 'chosen': 'c2', 'value': 'СИП-2 3х50+1х54,6+1х16',
        'evidence_refs': ['p14:native_text:17'],
        'reason': 'Уточнение марки.', 'confidence': 'high'})
    assert result['status'] == 'rejected'
    assert any('Недопустимое отношение' in reason for reason in result['reasons'])


def test_collect_fact_cases_skips_a_resolved_mark():
    facts = [{'role': 'conductor.mark', 'value': 'СИП-3 1х50',
              'raw': 'СИП-3 1х50', 'refs': ['p14:native_text:17'],
              'owner': 'ВЛЗ-10кВ', 'owner_id': 'x', 'sheet': 'ВЛ-6-10кВ'}]
    assert collect_fact_cases(facts, {}) == []
