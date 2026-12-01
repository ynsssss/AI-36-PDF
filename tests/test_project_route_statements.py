"""Explicit construction statements create a circuit; disputed values stay withheld.

Source: batch5/7161761 (PDF SHA-256 in the fixture).  Pages 8 and 13 state the
same two circuits with different lengths and a different starting pole; pages
15 and 28 repeat the same numbers in prose and in drawing labels.  A route must
therefore exist, and no value the sources disagree on may be published.
"""
import json
import subprocess
import sys
from pathlib import Path

import pymupdf
import pytest
from openpyxl import load_workbook

from ai36_pdf.project_routes import discover

FIXTURE = Path('tests/fixtures/native_route_7161761_p8_p13_p15_p28.json')


def source(pages=None):
    """Ряды evidence-индекса в том же виде, что отдаёт evidence_index()."""
    return {ref: {'text': rec['text'], 'page': rec.get('page'), 'method': rec.get('method')}
            for ref, rec in (pages or {}).items()}


def document():
    fixture = json.loads(FIXTURE.read_bytes())
    pages = [{'page': p['page'], 'native_text': p['native_text']} for p in fixture['pages']]
    return {'document': {'sha256': fixture['source_pdf_sha256']}, 'pages': pages}


def test_explicit_statements_create_independent_lv_and_hv_routes():
    routes, notes, _ = discover(document())
    assert [(r['name'], r['feeder'], r['supply'], r['sheet'], r['scope']) for r in routes] == [
        ('Строительство ВЛ 10 кВ ф.13 от ПС Каратун до проектируемой СТП', 'ф.13', 'ПС Каратун', 'ВЛ-6-10кВ', 'explicit_statement'),
        ('Строительство ВЛ 0,4 кВ Л.1 от СТП-162 до границы участка заявителя', 'Л.1', 'СТП-162', 'ВЛ-0,4кВ', 'explicit_statement')]
    assert [r['kind'] for r in routes] == ['ВЛ', 'ВЛ']
    assert [r['voltage'] for r in routes] == [10.0, 0.4]
    assert routes[1]['works'] == ['Строительство ВЛ 0,4 кВ']
    assert routes[1]['refs'] == ['p8:native_text:8', 'p13:native_text:12']


def test_disputed_length_pole_and_mark_are_withheld_with_their_sources():
    routes, notes, _ = discover(document())
    # A number both pages state differently is never resolved by majority or scope.
    assert [r['readings'] for r in routes] == [{}, {}]
    assert [r['start'] for r in routes] == [None, 'РУ 0,4 кВ СТП-162']
    disputes = {(n['text'], n['reason']) for n in notes if n['refs'][:1] == ['p8:native_text:8']}
    for first, second in [('0,700', '0,649'), ('0,300', '0,295')]:
        assert (f'ориентировочной протяженностью {first} км; ориентировочной протяженностью {second} км',
                'Разные источники указывают разную протяжённость участка; значение не присвоено.') in disputes
    assert ('существующей опоры №62; опоры №61', 'Разные источники указывают разную опору начала участка; начало не присвоено.') in disputes
    assert ('ВЛЗ 50 мм2; СИП 3х50', 'Разные источники указывают разные марки провода; марка не присвоена.') in disputes


def test_drawing_prose_and_mixed_heading_never_create_a_circuit():
    routes, notes, _ = discover(document())
    assert len(routes) == 2
    # p8:4 mixes two lines and ends on a bare "СТП -"; p15 states the work in prose.
    assert not [r for r in routes if 'СТП -' in r['name'] or 'предусматривается' in ' '.join(r['works'])]
    assert [n['text'] for n in notes if n['refs'] == ['p8:native_text:4']] == [
        'Строительство ВЛ 10 кВ ф.13 ПС Каратун и ВЛ 0,4 кВ Л.1 СТП -']
    # The drawing label on p28 repeats one value only: it is not a third reading.
    assert [c for r in routes for c in r['source_clauses']][0].startswith(
        'Строительство ВЛ 10 кВ проводом марки ВЛЗ 50 мм2')
    assert not [n for n in notes if 'L=649' in n['text'] or 'L=295' in n['text']]


def test_statement_agreeing_across_pages_publishes_its_value_and_start():
    first = 'Строительство ВЛ 10 кВ проводом марки СИП 3х50 от опоры №61 ВЛ 10 кВ ф.13 ПС Каратун до проектируемой СТП'
    second = '1. Строительство ВЛ 10 кВ проводом марки СИП 3х50 протяженностью 0,649\nкм от опоры №61 ВЛ 10 кВ ф.13 ПС Каратун до проектируемой СТП-162'
    routes, notes, _ = discover({'document': {'sha256': 'b' * 64}},
                                source({'a': {'text': first}, 'b': {'text': second}}))
    route, = routes
    assert (route['start'], route['readings']['length.route_km'][0]['value']) == ('оп.61', 0.649)
    assert route['readings']['conductor.mark'][0]['value'] == 'СИП 3х50'
    assert [n['reason'] for n in notes] == []


def test_alternative_and_negative_statements_remain_notes_not_routes():
    lines = ['Строительство ВЛ 0,4 кВ Л.1 от РУ 0,4 кВ СТП-162 до границы участка заявителя или до оп.5',
             'Строительство ВЛ 0,4 кВ Л.2 от РУ 0,4 кВ СТП-162 до границы участка заявителя не предусматривается',
             'Демонтаж ВЛ 0,4 кВ Л.3 от РУ 0,4 кВ СТП-162 до границы участка заявителя']
    routes, notes, _ = discover({'document': {'sha256': 'c' * 64}},
                                source({str(i): {'text': t} for i, t in enumerate(lines)}))
    assert [r['name'] for r in routes] == []
    assert len(notes) == len(lines)


def test_statement_without_a_named_supply_point_does_not_guess_an_owner():
    lines = ['Строительство ВЛ 10 кВ от опоры №61 до проектируемой СТП',
             'Строительство ВЛ 10 кВ от опоры №61 до проектируемой СТП Л.1']
    routes, _, _ = discover({'document': {'sha256': 'd' * 64}},
                            source({'a': {'text': lines[0]}, 'b': {'text': lines[1]}}))
    assert routes == []


def test_two_projected_substations_on_one_feeder_are_not_merged():
    head = 'Строительство ВЛ 10 кВ проводом марки СИП 3х50 от опоры №61 ВЛ 10 кВ ф.13 ПС Каратун до проектируемой '
    routes, notes, _ = discover({'document': {'sha256': 'f' * 64}},
                                source({'a': {'text': head + 'СТП-162'}, 'b': {'text': head + 'СТП-163'}}))
    assert routes == []
    assert [(n['text'], n['reason']) for n in notes] == [
        ('162; 163', 'Разные проектируемые ТП названы концом одного участка; участок не создан.')]


def test_ocr_copy_of_a_native_page_cannot_invent_a_length_dispute():
    native = 'Строительство ВЛ 10 кВ проводом марки СИП 3х50 от опоры №61 ВЛ 10 кВ ф.13 ПС Каратун до проектируемой СТП, ориентировочной протяженностью 0,649 км.'
    ocr = 'Строительство ВЛ 10 кВ проводом марки СИП Зх50 от опоры №61 ВЛ 10 кВ ф.13 ПС Каратун до проектируемой СТП, ориентировочной протяженностью 0,849 км.'
    rows = {'p1:native_text:0': {'text': native, 'page': 1, 'method': 'native_text'},
            'p1:ocr:0': {'text': ocr, 'page': 1, 'method': 'ocr'}}
    routes, notes, _ = discover({'document': {'sha256': 'e' * 64}}, rows)
    route, = routes
    assert 'length.route_km' not in route['readings']
    assert [(n['text'], n['refs']) for n in notes if 'ориентировочная' in n['reason']] == [
        ('ориентировочной протяженностью 0,649 км', ['p1:native_text:0'])]
    # Ни одного спора по длине: OCR-копия той же страницы не становится вторым источником.
    assert [n for n in notes if n['reason'].startswith('Разные источники')] == []


@pytest.mark.parametrize('text', [
    'Строительство ВЛ 10 кВ от опоры №61 ВЛ 10 кВ ф.13 ПС Каратун от опоры №62 до проектируемой СТП',
    'Строительство ВЛ 10 кВ от опоры №61 ВЛ 6 кВ ф.13 ПС Каратун до проектируемой СТП',
    'Строительство ВЛ 10 кВ от опоры №61 ВЛ 10, кВ ф.13 ПС Каратун до проектируемой СТП',
    'Строительство ВЛ 0,4 кВ Л.1 от РУ 10 кВ СТП-162 до границы участка заявителя',
    'Строительство ВЛ 0,4 кВ Л.1 от РУ 0,4 кВ СТП-162 до границы участка заявителя\nили до оп.5',
    'Строительство ВЛ 0,4 кВ Л.1 от РУ 0,4 кВ СТП-162 до границы участка заявителя,\n\nвариант — до оп.5',
])
def test_ambiguous_explicit_statement_is_not_a_route(text):
    routes, notes, _ = discover({'document': {'sha256': 'a' * 64}}, source({'a': {'text': text}}))
    assert routes == []
    assert any(n['refs'] == ['a'] for n in notes)


@pytest.mark.parametrize('qualifier', ['ориентировочной протяженностью 300 м', 'длина трассы: около 300 м', 'L=≈300 м'])
def test_one_approximate_reading_stays_in_notes_even_with_an_exact_agreement(qualifier):
    clause = 'Строительство ВЛ 0,4 кВ Л.1 от РУ 0,4 кВ СТП-162 до границы участка заявителя'
    routes, notes, _ = discover({'document': {'sha256': 'a' * 64}}, source({
        'a': {'text': f'{clause}, {qualifier}.'}, 'b': {'text': f'{clause}, длина 0,300 км.'}}))
    route, = routes
    assert 'length.route_km' not in route['readings']
    note, = [n for n in notes if 'ориентировочная' in n['reason']]
    assert qualifier in note['text'] and note['refs'] == ['a', 'b']


BASE = 'Строительство ВЛ 0,4 кВ Л.1 от РУ 0,4 кВ СТП-162 до границы участка заявителя'


def book(tmp_path, *blocks):
    pdf, out = tmp_path / 'source.pdf', tmp_path / 'book.xlsx'
    with pymupdf.open() as doc:
        for block in blocks:
            page = doc.new_page(width=850)
            page.insert_font(fontname='FixtureUnicode', fontbuffer=pymupdf.Font('helv').buffer)
            page.insert_text((25, 55), block, fontname='FixtureUnicode', fontsize=9)
            assert page.get_text().strip() == block
        doc.save(pdf)
    tpl = Path('artifacts/templates')
    subprocess.run([sys.executable, '-m', 'ai36_pdf', 'project-book', '--pdf', str(pdf),
                    '--template', str(tpl / 'canonical_blank.v10.xlsx'),
                    '--profile', str(tpl / 'canonical_template_profile.v10.json'),
                    '--output', str(out)], check=True)
    audit = json.loads(out.with_suffix('.project.json').read_bytes())
    wb = load_workbook(out)
    for write in audit['writes']:
        cell = wb[write['sheet']][write['cell']]
        assert cell.value == write['value']
        if write['field_key'] == 'length.route_km':
            assert cell.data_type == 'n'
    return audit


@pytest.mark.parametrize('positive', [BASE, 'Строительство ВЛ 0,4 кВ Л.1 СТП-162'])
def test_public_book_next_line_negation_blocks_statement_and_legacy(tmp_path, positive):
    audit = book(tmp_path, positive + '\nне предусматривается')
    assert audit['routes'] == []
    assert audit['facts'] == []
    assert any('не предусматривается' in n['text'] for n in audit['notes'])


@pytest.mark.parametrize('mark', ['проводом марки не определена', 'проводом марки', 'проводом марки СИП'])
def test_public_book_incomplete_mark_does_not_remove_owner_or_write_mark(tmp_path, mark):
    audit = book(tmp_path, f'{BASE} {mark}')
    route, = audit['routes']
    assert (route['feeder'], route['supply']) == ('Л.1', 'СТП-162')
    assert 'conductor.mark' not in route['readings']
    assert not any(f['field_key'] == 'conductor.mark' for f in audit['facts'])


@pytest.mark.parametrize('other', [180, 900])
def test_public_book_foreign_same_voltage_value_neither_cites_nor_conflicts(tmp_path, other):
    audit = book(tmp_path, BASE + ' длина трассы: 180 м',
                 f'Л.1 от СТП-162 и Л.2 от КТП-55, обе ВЛ 0,4 кВ. Только для Л.2 длина трассы: {other} м.')
    route, = audit['routes']
    claim, = route['readings']['length.route_km']
    assert claim['value'] == 0.18 and claim['refs'] == ['p1:native_text:0']
    assert not any('Разные источники' in n['reason'] for n in audit['notes'])


def test_public_book_preserves_true_context_conflict(tmp_path):
    audit = book(tmp_path, BASE + ' длина трассы: 180 м', 'ВЛ 0,4 кВ Л.1 от СТП-162: длина трассы 190 м.')
    route, = audit['routes']
    assert 'length.route_km' not in route['readings']
    assert not any(w['field_key'] == 'length.route_km' for w in audit['writes'])
    note, = [n for n in audit['notes'] if n['reason'].startswith('Разные источники')]
    assert (note['text'], note['refs']) == ('180 м; 190 м', ['p1:native_text:0', 'p2:native_text:0'])


def _ocr(blocks):
    return {f'p{page}:ocr:{i}': {'text': text, 'page': page, 'method': 'ocr'}
            for page, items in blocks.items() for i, text in enumerate(items)}


def test_ocr_statement_split_across_blocks_is_assembled_from_literal_forms():
    rows = _ocr({13: [
        'Строительство отпаечной ВЛ 0,4 кВ NZ КТП -601 от сущ. оп. №78 проводом СИП-4 4x16',
        '-',
        'длиной 0.040 км по вновь устанавливаемым железобетонным опорам на стойках СВ95-35 do',
        'участка заявителя.',
        'расчетное максимальное падение напряжение на ВЛ 0,4 кВ Л2 КТП -601',
    ]})
    rows['p7:native_text:4'] = {
        'text': '1.Строительство ВЛ 0,4кВ проводом СИП 4х16мм2 от опоры №78 '
                'ВЛ 0,4 кВ Л.2 КТП -601, ориентировочной протяжённостью 0,045 км',
        'page': 7, 'method': 'native_text'}
    routes, notes, _ = discover({'document': {'sha256': 'a' * 64}}, rows,
                                distinct_sections=True)
    route, = routes
    assert (route['feeder'], route['supply'], route['start'], route['end']) == (
        'Л2', 'КТП-601', 'сущ. оп. №78', 'участок заявителя')
    assert route['readings']['conductor.mark'][0]['value'] == 'СИП-4 4x16'
    assert 'length.route_km' in route['held_fields']
    assert 'length.route_km' not in route['readings']
    assert route['refs'] == ['p13:ocr:0', 'p13:ocr:1', 'p13:ocr:2', 'p13:ocr:3', 'p13:ocr:4']
    assert {(r['kind'], r['raw'], r['value']) for r in route['repairs']} == {
        ('boundary', 'do', 'до'), ('feeder', 'NZ', 'Л2')}
    dispute, = [n for n in notes if n['reason'].startswith('Разные источники')]
    assert '0.040' in dispute['text'] and '0,045' in dispute['text']
    readings = {r['raw']: r['refs'] for r in dispute['readings']}
    assert readings['0.040 км'] == ['p13:ocr:0', 'p13:ocr:1', 'p13:ocr:2', 'p13:ocr:3']
    assert readings['ориентировочной протяжённостью 0,045 км'] == ['p7:native_text:4']


def test_cross_block_assembly_stops_at_a_new_sentence():
    rows = _ocr({13: [
        'Строительство отпаечной ВЛ 0,4 кВ Л2 КТП -601 от сущ. оп. №78 проводом СИП-4 4x16',
        'Монтаж выносного щита учета НКУ-ЩУ-3-4',
        'длиной 0.040 км до участка заявителя',
    ]})
    routes, notes, _ = discover({'document': {'sha256': 'a' * 64}}, rows,
                                distinct_sections=True)
    assert routes == []
    assert any(n['refs'] == ['p13:ocr:0'] for n in notes)


def test_damaged_feeder_without_clean_same_page_reading_is_not_guessed():
    rows = _ocr({10: [
        'Строительство отпаечной ВЛ 0,4 кВ AZ КТП -601 от сущ. оп. №78 проводом СИП-4 4x16',
        'длиной 0.040 км по вновь устанавливаемым железобетонным опорам do',
        'участка заявителя.',
    ]})
    routes, notes, _ = discover({'document': {'sha256': 'a' * 64}}, rows,
                                distinct_sections=True)
    assert routes == []
    assert any(n['refs'] == ['p10:ocr:0'] for n in notes)


def test_pole_to_applicant_requires_a_named_supply():
    rows = _ocr({1: ['Строительство ВЛ 0,4 кВ от сущ. оп. №78 до участка заявителя']})
    routes, notes, _ = discover({'document': {'sha256': 'a' * 64}}, rows,
                                distinct_sections=True)
    assert routes == []
    assert any(n['refs'] == ['p1:ocr:0'] for n in notes)
