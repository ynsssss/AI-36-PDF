from copy import deepcopy
from pathlib import Path
import os

import pytest


def _extract(pages, routes=(), exclude=()):
    from ai36_pdf.project_document_facts import extract_project_facts

    document = {'pages': []}
    index = {}
    for page, blocks in pages.items():
        native = [{'text': text, 'bbox_pt': box} for text, box in blocks]
        document['pages'].append({'page': page, 'native_text': {'blocks': native}})
        for i, block in enumerate(native):
            ref = f'p{page}:native_text:{i}'
            if ref not in exclude:
                index[ref] = {'page': page, 'method': 'native_text',
                              'text': block['text'], 'box': block['bbox_pt']}
    before = deepcopy((document, routes, index))
    facts = extract_project_facts(document, routes, index)
    assert before == (document, routes, index)
    assert all(f['refs'] and set(f['refs']) <= index.keys() for f in facts)
    return facts


def _block(text, y, left=10, right=300, height=10):
    return text, (left, y, right, y + height)


def _tep(*rows):
    return [_block('Основные технико-экономические показатели объекта:', 50),
            _block('№п/п\nНаименование характеристики\nЕдиница\nизмерения\nКол-во\nПримечание', 70),
            *[_block(row, 90 + i * 16) for i, row in enumerate(rows)]]


def test_station_identity_and_competing_ratings():
    facts = _extract({3: [_block('1. Установка КТП 6/0,4 кВ на 63 кВА №41. Мнемокод 20010', 10),
                          *_tep('1\nМощность КТП\nкВА\n100')],
                      9: [_block('Проектируемая КТП-41\n 80кВА 6/0.4кВ', 65),
                          _block('Проектируемая КТП-42\n 40кВА 10/0.4кВ', 110),
                          _block('Существующая КТП-43 160 кВА', 140)]})
    power = [f for f in facts if f['role'] == 'station.power_kva']
    assert {(f['owner'], f['value']) for f in power} == {
        ('КТП №41', 63), ('КТП №41', 100), ('КТП №41', 80), ('КТП №42', 40)}
    assert len({f['owner_id'] for f in power if f['owner'] == 'КТП №41'}) == 1
    assert len({f['owner_id'] for f in power}) == 2
    assert {f['value'] for f in facts if f['role'] == 'station.voltage_ratio'} == {'6/0,4', '10/0,4'}
    assert any(f['value'] == '20010' for f in facts)


def test_tep_separates_measurement_roles_and_never_binds_by_voltage():
    routes = [{'id': f'r:{i}', 'name': f'ВЛ 6 кВ ф.{i} ПС Ясная',
               'voltage': 6, 'sheet': 'ВЛ-6-10кВ'} for i in (1, 2)]
    blocks = [_block('5\nУстановка опор 6 кВ\nшт.\n99', 25), *_tep(
        '1\nСтроительная длина ВЛЗ-6кВ\nм.\n120',
        '2\nПровод СИП-3 1х50 в 3 нитки\nм.\n125',
        '3\nУстановка одностоечных опор 6кВ\nшт.\n7',
        '4\nУстановка трехстоечных опор 6кВ\nшт.\n7',
        '5\nУстановка одностоечных опор 6кВ\nшт.\n8',
        '6\nУстановка двухстоечных опор 6кВ\nшт.\n1,5',
        '7\nУстановка стоек 6кВ\nшт.\n40',
    ), _block('Раздел другой ведомости', 205), _block('8\nУстановка опор 6кВ\nшт.\n90', 222)]
    facts = _extract({5: blocks}, routes)
    assert {f['role'] for f in facts} >= {'length.construction_m', 'conductor.length_m', 'conductor.mark'}
    counts = [f for f in facts if f['role'] == 'support.count']
    assert sorted(f['value'] for f in counts) == [7, 7, 8]
    assert len({f['owner_id'] for f in counts}) == 2
    assert all(f['owner_id'] not in {'r:1', 'r:2'} for f in facts)
    assert not any(f['owner_id'] == 'r:1' for f in _extract({5: blocks}, routes[:1]))
    assert any('в 3 нитки' in f.get('condition', '') for f in facts)


def test_corrupt_conductor_mark_does_not_contaminate_typed_length():
    facts = _extract({5: _tep('1\nСтроительная длина ВЛИ-0,4 кВ\nм.\n120',
                             '2\nПровод СИП-3 1 ģ50 в 3 нитки\nм.\n125',
                             '3\nПровод СИП-2 3х35+1х54,6\nм.\n120')})
    bad = next(f for f in facts if f['role']=='conductor.mark' and 'ģ' in f['raw'])
    good = next(f for f in facts if f['role']=='conductor.mark' and '3х35' in f['raw'])
    assert bad.get('withheld_reason') and not good.get('withheld_reason')
    assert good['value']=='СИП-2 3х35+1х54,6'
    assert {f['value'] for f in facts if f['role']=='conductor.length_m'}=={120,125}


def test_damaged_conductor_mark_is_repaired_by_clean_readings():
    facts = _extract({
        3: _tep('1\nСтроительная длина ВЛЗ-10кВ\nм.\n649',
                '2\nПровод СИП-3 1 ģ50 в 3 нитки\nм.\n655'),
        9: [_block('Строительная длина ВЛЗ-10кВ от оп.61', 10),
            _block('СИП-3 1х50', 40)],
        10: [_block('Принятые марки проводов', 10),
             _block('СИП-3 1х50', 40)],
    })
    mark, = [f for f in facts if f['role'] == 'conductor.mark']
    assert 'withheld_reason' not in mark
    assert mark['value'] == 'СИП-3 1х50'
    assert 'ģ' in mark['raw'] and 'СИП-3 1х50' in mark['raw']
    assert any(ref.startswith('p9:') for ref in mark['refs'])
    assert any(ref.startswith('p10:') for ref in mark['refs'])


def test_damaged_conductor_mark_needs_two_clean_pages():
    facts = _extract({
        3: _tep('1\nПровод СИП-3 1 ģ50\nм.\n655'),
        9: [_block('СИП-3 1х50', 10)],
    })
    mark, = [f for f in facts if f['role'] == 'conductor.mark']
    assert mark.get('withheld_reason')


def test_damaged_conductor_mark_ignores_longer_clean_form():
    # The clean form adds a conductor. Resolving the glyph must not add it.
    facts = _extract({
        3: _tep('1\nПровод СИП-3 1 ģ50\nм.\n655'),
        9: [_block('СИП-3 1х50+1х16', 10)],
        10: [_block('СИП-3 1х50+1х16', 40)],
    })
    mark, = [f for f in facts if f['role'] == 'conductor.mark']
    assert mark.get('withheld_reason')


def test_damaged_conductor_mark_stays_withheld_without_clean_reading():
    facts = _extract({3: _tep('1\nПровод СИП-3 1 ģ50\nм.\n655')})
    mark, = [f for f in facts if f['role'] == 'conductor.mark']
    assert mark.get('withheld_reason')


def test_climate_prose_pair_sets_both_districts():
    facts = _extract({2: [_block(
        '2 Расчетные климатические условия II район по ветру, II по гололеду', 10)]})
    got = {f['role']: f['value'] for f in facts
           if f['role'] in ('project.ice_district', 'project.wind_district')}
    assert got == {'project.ice_district': 2, 'project.wind_district': 2}
    assert all(f['sheet'] is None for f in facts if f['role'] in got)


def test_explicit_complete_route_in_table_row_binds_unique_route():
    route = {'id': 'r:main', 'name': 'ВЛ 6 кВ ф.2 ПС Ясная', 'voltage': 6, 'sheet': 'ВЛ-6-10кВ'}
    facts = _extract({3: _tep('1\nСтроительная длина ВЛЗ-6кВ ф. 2 ПС Ясная\nм\n200')}, [route])
    assert [(f['owner_id'], f['sheet'], f['value']) for f in facts] == [('r:main', 'ВЛ-6-10кВ', 200)]


def test_agreeing_readings_merge_but_preserve_literal_variants():
    blocks = [_block('Установка СТП 10/0,4 кВ на 16 кВА №4', 10),
              *_tep('1\nМощность СТП\nкВА\n16')]
    power = [f for f in _extract({2: blocks}) if f['role'] == 'station.power_kva']
    assert len(power) == 1
    assert '16 кВА' in power[0]['raw'] and 'Мощность СТП\nкВА\n16' in power[0]['raw']
    assert len(power[0]['refs']) == 4


def test_station_mnemonic_links_repeated_anonymous_drawings_to_numbered_station():
    facts = _extract({3: [_block('Установка СТП 10/0,4 кВ на 16 кВА №41. Мнемокод 20010', 10)],
                      9: [_block('Установка СТП 10/0,4 кВ на 16 кВА. Мнемокод 20010', 10)],
                      10: [_block('Установка СТП 10/0,4 кВ на 50 кВА', 10)]})
    assert [(f['owner'], f['value'], len(f['refs'])) for f in facts if f['role']=='station.power_kva' and not f.get('unassigned')] == [('СТП №41',16,2)]
    assert any(f.get('unassigned') and f['value']==50 for f in facts)


def test_climate_pair_uses_row_geometry_and_explicit_column_order():
    blocks = [_block('Радон климатических условий по', 10, 10, 130),
              _block('20лоледу/Ветру', 23, 42, 120), _block('3/2', 17, 220, 240),
              _block('9/8', 50, 220, 240),
              _block('Нормативная скорость ветра', 75, 10, 180), _block('29 м/с.', 75, 200, 249)]
    actual = {r['role']:(r['value'],r['unit']) for r in _extract({2:blocks})}
    assert actual == {'project.ice_district':(3,None), 'project.wind_district':(2,None),
                      'climate.wind_speed':(29,'м/с')}


def test_same_voltage_does_not_continue_group_past_different_named_circuit():
    facts = _extract({3: _tep('1\nСтроительная длина ВЛЗ-6кВ ф. 2 ПС Ясная\nм\n200',
                             '2\nУстановка одностоечных опор ВЛЗ-6кВ ф. 3 ПС Ясная\nшт\n1',
                             '3\nПровод СИП-3 1х50\nм\n220')})
    conductor = next(f for f in facts if f['role'] == 'conductor.length_m')
    assert 'ф. 2' not in conductor['owner'] and 'p3:native_text:2' not in conductor['refs']


def test_tep_uses_header_order_and_converts_fractional_kilometres():
    blocks = _tep('1\nСтроительная длина ВЛИ-0,4 кВ\n0,125\nкм')
    blocks[1] = _block('№п/п\nНаименование характеристики\nКол-во\nЕд. изм.', 70)
    length, = _extract({4: blocks})
    assert (length['role'], length['value'], length['unit']) == ('length.construction_m', 125, 'м')
    assert '0,125\nкм' in length['raw']


def _ledger(y, label='Одноцепные ВЛЗ-6кВ'):
    return [_block('Сводная ведомость опор', y, 140, 250),
            _block('N опор\nТип опоры,\nлист типового проекта\nНаименование\nКол.', y + 18, 30, 310, 18),
            _block(label, y + 40, 120, 230),
            _block('2, 3\nМ-8\nШифр 11', y + 57, 30, 125, 22),
            _block('Промежуточная опора\nна базе стоек СВ 80\n2', y + 57, 150, 305, 22),
            _block('4\nМ-8*\nШифр 11', y + 88, 31, 125, 22),
            _block('Анкерная опора (с укосом)', y + 85, 150, 280, 28),
            _block('1', y + 96, 298, 305),
            _block('Всего опор:\n3', y + 118, 190, 306)]


def test_schedule_keeps_mark_rows_and_correct_count_cells():
    facts = _extract({2: [*_ledger(20), *_ledger(180)]})
    counts = [f for f in facts if f['role'] == 'support.count']
    marks = {f['owner_id']: f['value'] for f in facts if f['role'] == 'support.mark'}
    assert len(marks) == 4
    assert sorted((marks[f['owner_id']], f['value']) for f in counts) == [('М-8', 2)] * 2 + [('М-8*', 1)] * 2
    assert any('с укосом' in f['raw'] and f['refs'][-1] == 'p2:native_text:7' for f in counts)
    assert [f['value'] for f in facts if f['role'] == 'support.total_count'] == [3, 3]


def test_schedule_does_not_borrow_unindexed_or_off_column_quantity():
    blocks = _ledger(20)
    blocks[7] = _block('1', 116, 800, 805)
    facts = _extract({2: blocks}, exclude=('p2:native_text:4',))
    assert not any(f['role'] == 'support.count' for f in facts)


@pytest.mark.parametrize('description,attributes', [
    ('Анкерная двухстоечная опора на базе стоек СВ-110-5,5',
     {'support.kind':'Анкерная','support.anchor_required':'Да','support.pole_mark':'СВ-110-5,5'}),
    ('Концевая двухстоечная опора (один укос анкерный) на базе стоек СВЗ 80-3',
     {'support.kind':'Концевая','support.pole_mark':'СВЗ 80-3'}),
    ('Анкерная двухстоечная опора на базе стоек СВЗ 80-3, стойки СВЗ 95-3.5',
     {'support.kind':'Анкерная','support.anchor_required':'Да'}),
    ('двухстоечная опора', {}),
])
def test_support_attributes_use_only_explicit_roles_in_one_ledger_row(description,attributes):
    blocks = _ledger(20)
    blocks[6] = _block(description,105,150,280,28)
    fact, = [f for f in _extract({1:blocks}) if f['role']=='support.pole_count']
    assert fact['value']==2 and fact['support_numbers']==[4]
    assert fact.get('support_attributes',{})==attributes


def test_common_schedule_angle_is_not_confirmed_for_each_support():
    blocks = _ledger(20)
    blocks[3] = _block('2, 3\nМ-8 70 °\nШифр 11', 77, 30, 125, 22)
    facts = _extract({2:blocks})
    marks = {f['value'] for f in facts if f['role']=='support.mark'}
    angle, = [f for f in facts if f['role']=='support.angle_deg']
    assert marks=={'М-8','М-8*'} and angle['withheld_reason'] and 'М-8 70 °' in angle['raw']
    assert [f['value'] for f in facts if f['role']=='support.count']==[2,1]


@pytest.mark.parametrize('description,expected', [
    ('Угловая трёхстоечная на базе стоек СВЗ 105-5', 3),
    ('Анкерная двухстоечная опора на базе стоек СВЗ 95-3.5', 2),
    ('Одноцепная промежуточная опора на базе стоек СВЗ 95-3.5', None),
    ('Комплект для трехстоечной опоры на базе стоек СВЗ 95-3.5', None),
    ('Угловая трехстоечная или двухстоечная опора', None),
    ('Угловая трехстоечная на базе стоек СВЗ 105-5, вариант уточняется', None),
])
def test_posts_per_support_not_number_of_objects(description,expected):
    blocks = _ledger(20)
    blocks[4] = _block(description+'\n2', 77, 150, 305, 22)
    facts = _extract({2:blocks})
    poles = [f for f in facts if f['role']=='support.pole_count']
    assert [f['value'] for f in poles]==([] if expected is None else [expected])
    if poles:
        f,=poles
        assert f['unit']=='шт' and 'опоры 2, 3' in f['owner'] and f['support_numbers']==[2,3]
        assert f['field']=='Количество стоек на одну опору' and description in f['raw']
        assert f['refs']==[f'p2:native_text:{i}' for i in (0,1,2,3,4,8)]
        assert [(x['value'],x['unit']) for x in facts if x['role']=='support.count' and x['owner_id']==f['owner_id']]==[(2,'шт')]


@pytest.mark.parametrize('case',['wrong_footer','duplicate_support','bad_quantity','no_index','neighbor_row'])
def test_posts_require_reconciled_ledger_and_same_row(case):
    blocks = _ledger(20)
    description='Угловая трехстоечная на базе стоек СВЗ 105-5'
    blocks[4] = _block(description+'\n2',77,150,305,22)
    if case=='wrong_footer': blocks[8]=_block('Всего опор:\n4',138,190,306)
    if case=='duplicate_support': blocks[5]=_block('3\nМ-8*\nШифр 11',108,31,125,22)
    if case=='bad_quantity': blocks[4]=_block(description+'\n3',77,150,305,22)
    if case=='neighbor_row': blocks[4]=_block(description+'\n2',155,150,305,22)
    facts=_extract({2:blocks},exclude=('p2:native_text:4',) if case=='no_index' else ())
    assert not any(f['role']=='support.pole_count' for f in facts)


def test_original_pdf_pages_when_available():
    source = os.environ.get('AI36_PROJECT_FACTS_PDF')
    if not source:
        pytest.skip('set AI36_PROJECT_FACTS_PDF to the original 7161761 PDF')
    import pymupdf
    from ai36_pdf.pdf_extract import _native_blocks

    with pymupdf.open(Path(source)) as pdf:
        facts = _extract({page: [(b['text'], b['bbox_pt']) for b in _native_blocks(pdf[page - 1])]
                          for page in (13, 28)})
    assert {f['value'] for f in facts if f['role'] == 'station.power_kva' and f['owner'] == 'СТП №162'} == {16}
    assert any(f['role'] == 'station.voltage_ratio' and f['value'] == '10/0,4' for f in facts)
    assert sorted(f['value'] for f in facts if f['role'] == 'support.count' and f['refs'][0].startswith('p13:')) == [1, 2, 2, 2, 9, 10]
    assert sorted(f['value'] for f in facts if f['role'] == 'support.count' and f['refs'][0].startswith('p28:')) == [1, 1, 1, 2, 2, 2, 8, 9]
    assert sorted(f['value'] for f in facts if f['role'] == 'support.total_count') == [12, 14]
    poles=[f for f in facts if f['role']=='support.pole_count']
    assert sorted((f['sheet'],f['support_numbers'],f['value']) for f in poles)==sorted([
        ('ВЛ-6-10кВ',[2,8],3),('ВЛ-0,4кВ',[12],2),('ВЛ-0,4кВ',[1],3),('ВЛ-0,4кВ',[3],3)])
    assert {f['value'] for f in facts if f['role'] == 'length.construction_m'} == {295, 649}
    assert {f['value'] for f in facts if f['role'] == 'conductor.length_m'} == {295, 655}
