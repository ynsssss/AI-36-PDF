"""Native, cross-page wire extent: acceptance on source pages, not a manual fact."""
import json
import os
from pathlib import Path

import pymupdf
import pytest
from openpyxl import load_workbook

from ai36_pdf.cli import main

ROOT = Path(__file__).resolve().parents[1]
T = ROOT / 'artifacts/templates'


@pytest.mark.parametrize('schedule', [True, False])
def test_pdf_only_writes_extent_not_route_length(tmp_path, schedule):
    original = Path(os.environ.get('AI36_PROJECT_FACTS_PDF') or ROOT / 'artifacts/deliveries/batch5_20261103.v1/incoming/7161761/source.pdf')
    if not original.is_file():
        pytest.skip('local real source PDF required')
    pdf = tmp_path/'subset.pdf'
    # Fresh native extraction; page numbers and document SHA differ from the live project.
    with pymupdf.open(original) as source, pymupdf.open() as doc:
        for n in [8, 13, 28] + ([42] if schedule else []):
            doc.insert_pdf(source, from_page=n-1, to_page=n-1)
        doc.save(pdf)
    out = tmp_path/'result'
    main(['run', '--project', '--pdf-only', '--without-llm', '--pdf', str(pdf), '--output', str(out),
          '--template', str(T/'canonical_blank.v11.xlsx'), '--profile', str(T/'canonical_template_profile.v11.json')])
    with (out/'project.project.json').open() as f:
        audit = json.load(f)
    wb = load_workbook(out/'project.xlsx')
    try:
        lv = wb['ВЛ-0,4кВ']
        assert 'Л.1' in lv['O4'].value
        assert lv['AB4'].value is None and wb['ВЛ-6-10кВ']['AC4'].value is None
        assert lv['P4'].value is None
        conflict, = [n for n in audit['notes'] if n.get('code') == 'route_wire_mark_conflict'
                     and 'Л.1' in n['owner']]
        assert 'СИП 3х50 мм2' in conflict['text'] and 'СИП 3х50+1х54,6+1х16мм2' in conflict['text']
        assert 'Подвес провода СИП-2 3х50+1х54,6+1х16' in ' '.join(conflict['text'].split())
        assert set(conflict['refs']) == {'p1:native_text:8','p2:native_text:12','p3:native_text:94'}
        assert any(row[1] == conflict['text'] and row[3] == 'Страницы PDF: 1, 2, 3'
                   for row in wb['Примечания и источники'].values)
        # The TEP row is local to its table: no station or line number in the row.
        tep, = [f for f in audit['project_facts'] if f['role'] == 'conductor.mark' and '3ģ50' in f['raw']]
        assert 'p2:native_text:30' in tep['refs'] and tep['owner_id'] != conflict['owner_id']
        facts = [f for f in audit['facts'] if f['field_key'] == 'length.wire_km']
        if schedule:
            assert (lv['AC4'].value, lv['AC4'].data_type) == (0.295, 'n')
            fact, = facts
            assert fact['entity_id'] == next(r['id'] for r in audit['routes'] if r.get('start') == 'РУ 0,4 кВ СТП-162')
            texts = [r['text'] for r in fact['provenance']]
            assert any('до участка заявителя' in s for s in texts)
            assert any(s.strip() == 'L=295м' for s in texts)
            assert any('Подвес провода' in s and 'м.\n295' in s for s in texts)
        else:
            assert lv['AC4'].value is None and not facts
    finally:
        wb.close()


def _block(text, box, ref, lines):
    return {'ref': ref, 'text': text, 'box': box, 'layout': {'lines': lines}}


def _line(text, box, origin=(0, 0), direction=(0.6, 0.8)):
    return dict(bbox=box, dir=direction, spans=[dict(text=text, origin=origin, size=10)])


@pytest.mark.parametrize('case', ['valid', 'station', 'feeder', 'end', 'start', 'ambiguous_owner',
                                  'other_label', 'two_dimensions', 'wrong_angle', 'too_far', 'outside', 'downlead'])
def test_split_label_needs_one_directional_dimension_and_complete_section(case):
    from ai36_pdf.project_wire_extent import _captions

    text = 'Подвес провода СИП-2 3х35+1х54,6 от РУ 0,4 кВ КТП-98 Л.12 до границы участка заявителя протяженностью'
    if case == 'downlead':
        text = text.replace('Подвес провода', 'Спуск провода')
    label = _block(text, (10, 10, 130, 150), 'label', [_line(text, (10, 10, 130, 150), (24, 26))])
    dimension = _block('L=82,5м', (40, 59, 70, 89), 'dim', [_line('L=82,5м', (40, 59, 70, 89), (45, 71))])
    owner = dict(id='test-route', kind='ВЛ', voltage=0.4, supply='КТП-98', feeder='Л.12',
                 start='РУ 0,4 кВ КТП-98', end='граница участка заявителя')
    if case in ('station', 'feeder', 'end', 'start'):
        k, v = {'station': ('supply','КТП-9'), 'feeder': ('feeder','Л.1'), 'end': ('end','опора №2'),
                'start': ('start','РУ 6 кВ КТП-98')}[case]
        owner[k] = v
    if case == 'wrong_angle':
        dimension['layout']['lines'][0]['dir'] = (1,0)
    if case == 'too_far':
        dimension['layout']['lines'][0]['spans'][0]['origin'] = (45,100)
    if case == 'outside':
        dimension['box'] = (140, 59, 170, 89)
    blocks, routes = [label,dimension], [owner]
    if case == 'ambiguous_owner':
        routes.append(dict(owner, id='other'))
    if case == 'two_dimensions':
        blocks.append(dict(dimension, ref='second', text='L=18м'))
    if case == 'other_label':
        blocks.append(dict(label, ref='other', text='Соседний участок'))
    found = list(_captions(blocks,routes))
    if case == 'valid':
        assert len(found) == 1 and float(found[0][3]) == 0.0825 and found[0][4] == ['label','dim']
    else:
        assert not found


@pytest.mark.parametrize('case', ['valid','route_total','wrong_column','wrong_unit','missing_group','shifted_number'])
def test_independent_work_quantity_needs_its_semantic_row_and_column(case):
    from ai36_pdf.project_wire_extent import _work_rows

    title = _block('Ведомость объемов работ', (40,5,80,10), 'title', [])
    heads = [('№',5,12),('п/п',4,13),('Наименование',38,64),('Ед.',76,84),('изм.',76,86),
             ('Количество',93,109),('Примечания',120,139)]
    header = _block('header',(4,19,139,29),'header',[_line(t,(a,19,b,29)) for t,a,b in heads])
    group = _block('Строительные работы ВЛИ-0,4кВ',(40,31,85,40),'group',[])
    name = 'Строительная длина ВЛИ' if case == 'route_total' else 'Подвес провода СИП-2 3х35+1х54,6'
    x = 125 if case == 'wrong_column' else 100
    y = 70 if case == 'shifted_number' else 55
    row = _block('row',(6,50,108,80),'work',[_line('9',(6,50,10,58)),_line(name,(18,50,74,58)),
                _line('шт.' if case == 'wrong_unit' else 'м',(76,50,83,58)), _line('82,5',(x,y,x+4,y+8))])
    if case == 'missing_group':
        group['text'] = 'Существующие ВЛИ-0,4кВ'
    found = list(_work_rows([title, header, group, row]))
    if case == 'valid':
        assert len(found) == 1 and float(found[0][2]) == 0.0825
    else:
        assert not found
