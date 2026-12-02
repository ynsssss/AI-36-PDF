"""Requested active power belongs to a connection contract, not to line equipment."""
import json
from pathlib import Path

import pymupdf
import pytest
from openpyxl import load_workbook

from ai36_pdf.cli import main

ROOT = Path(__file__).resolve().parents[1]
ROLE = 'connection.requested_power_kw'


def run(pdf, out):
    t = ROOT/'artifacts/templates'
    main(['run','--project','--pdf-only','--without-llm','--pdf',str(pdf),'--output',str(out),
          '--template',str(t/'canonical_blank.v11.xlsx'),'--profile',str(t/'canonical_template_profile.v11.json')])
    return load_workbook(out/'project.xlsx'), json.loads((out/'project.project.json').read_bytes())


def test_requested_power_in_original_assignment_and_connection_sheet(tmp_path):
    original = ROOT/'artifacts/deliveries/batch5_20261103.v1/incoming/7161522/source.pdf'
    if not original.is_file():
        pytest.skip('local 7161522 original required')
    pdf = tmp_path/'source.pdf'
    with pymupdf.open(original) as source, pymupdf.open() as doc:
        for p in (3, 6):
            doc.insert_pdf(source, from_page=p, to_page=p)
        doc.save(pdf)
    w,a = run(pdf, tmp_path/'result')
    try:
        f, = [f for f in a['project_facts'] if f['role']==ROLE]
        assert (f['value'], f['unit'], f['sheet']) == (150,'кВт',None)
        assert '2026/ПС/Т599' in f['owner'] and 'присоединение' in f['owner'].lower()
        assert 'Максимальная мощность 150.0 кВт' in f['raw']
        assert 'Итоговая запрашиваемая к присоединению мощность: 150,0 кВт' in f['raw']
        assert {r.split(':')[0] for r in f['refs']} == {'p1','p2'}
        assert {'p1:native_text:2','p1:native_text:5','p1:native_text:6'} <= set(f['refs'])
        row, = [r for r in w['Характеристики проекта'].rows if r[0].value==f['owner'] and r[1].value==f['field']]
        assert (row[2].value,row[2].data_type,row[3].value)==(150,'n','кВт')
        assert '150' not in w['ВЛ-0,4кВ']['H4'].value and not any(x['field_key']==ROLE for x in a['writes'])
    finally:
        w.close()


@pytest.mark.parametrize('case', ['matches','disagrees','other_contract','apparent_power','next_column','two_contracts','alternative'])
def test_contract_scope_and_conflict_in_workbook(tmp_path, case):
    key = '2024/ТУ/Д74'
    power = 'Максимальная мощность 12,5 кВт, уровень напряжения 0,38 кВ;'
    lines = ['Задание на проектирование объекта','1.','Основание для проектирования',
             'Договор ТП №'+key+', заявитель — собственник участка.',
             '2.','Вид работ:', 'Реконструкция','6.','§',
             'Основные технико-экономические показатели объекта:', '§',power]
    if case=='alternative':
        lines.append('либо 15 кВт после уточнения заявки')
    lines.extend(['8.', 'Особые условия:'])
    amount = '18' if case=='disagrees' else '12.5'
    unit = 'кВА' if case=='apparent_power' else 'кВт'
    footer = 'Договор № '+('2024/ТУ/Д741' if case=='other_contract' else key)
    pdf = tmp_path/'source.pdf'
    with pymupdf.open() as doc:
        page = doc.new_page()
        font = pymupdf.Font('helv').buffer
        page.insert_font(fontname='Body',fontbuffer=font)
        for i,line in enumerate(lines):
            page.insert_text((25,45+22*i),line,fontname='Body',fontsize=10)
        page = doc.new_page()
        page.insert_font(fontname='Body',fontbuffer=font)
        page.insert_text((25,45),'Мощность трансформатора 63 кВА.',fontname='Body',fontsize=10)
        page.insert_text((25,80),f'Итоговая запрашиваемая к присоединению мощность: {amount} {unit}',fontname='Body',fontsize=10)
        page.insert_text((340 if case=='next_column' else 25,120),footer,fontname='Body',fontsize=10)
        if case=='two_contracts':
            page.insert_text((25,165),'Договор № 2024/ТУ/Д75',fontname='Body',fontsize=10)
        doc.save(pdf)
    w,a = run(pdf, tmp_path/'book')
    try:
        fs = [f for f in a['project_facts'] if f['role']==ROLE]
        assert any(f['role']=='project.work_kind' and f['value']=='Реконструкция' for f in a['project_facts'])
        rows = [row for row in w['Характеристики проекта'].values if row[0]=='Присоединение по договору ТП №'+key] if 'Характеристики проекта' in w else []
        if case=='matches':
            assert [f['value'] for f in fs]==[12.5] and [r[2:4] for r in rows]==[(12.5,'кВт')]
        elif case=='disagrees':
            assert {f['value'] for f in fs}=={12.5,18}
            assert len(rows)==2 and all(r[2] is None and 'Разночтение' in str(r[7]) for r in rows)
            assert all(any(f['raw']==r[4] for r in rows) for f in fs)
        else:
            assert not fs and not rows
    finally:
        w.close()


def test_four_segment_contract_id(tmp_path):
    """A contract number may carry a fourth segment (branch/number/suffix)."""
    key = '2026/ПрЭС/26253/Т88'
    lines = ['Задание на проектирование объекта', '1.', 'Основание для проектирования',
             'Договор ТП №' + key + ', заявитель — собственник участка.',
             '2.', 'Вид работ:', 'Капитальное строительство', '6.', '§',
             'Основные технико-экономические показатели объекта:', '§',
             'Максимальная мощность 15,0 кВт, уровень напряжения 0,38 кВ;',
             '8.', 'Особые условия:']
    pdf = tmp_path / 'source.pdf'
    with pymupdf.open() as doc:
        page = doc.new_page()
        font = pymupdf.Font('helv').buffer
        page.insert_font(fontname='Body', fontbuffer=font)
        for i, line in enumerate(lines):
            page.insert_text((25, 45 + 22 * i), line, fontname='Body', fontsize=10)
        page = doc.new_page()
        page.insert_font(fontname='Body', fontbuffer=font)
        page.insert_text((25, 45), 'Итоговая запрашиваемая к присоединению мощность: 15,0 кВт',
                         fontname='Body', fontsize=10)
        page.insert_text((25, 80), 'Договор № ' + key, fontname='Body', fontsize=10)
        doc.save(pdf)
    w, a = run(pdf, tmp_path / 'book')
    try:
        f, = [f for f in a['project_facts'] if f['role'] == ROLE]
        assert f['value'] == 15.0
        assert key in f['owner']
    finally:
        w.close()
