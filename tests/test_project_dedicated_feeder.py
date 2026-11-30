"""Dedicated feeder designation in a multiline construction item, not an MTP inlet."""
import json
from pathlib import Path

import pymupdf
import pytest
from openpyxl import load_workbook

from ai36_pdf.cli import main

ROOT = Path(__file__).resolve().parents[1]
T = ROOT/'artifacts/templates'
LV = 'ВЛ-0,4кВ'


def run(pdf, out):
    main(['run','--project','--pdf-only','--without-llm','--pdf',str(pdf),'--output',str(out),
          '--template',str(T/'canonical_blank.v11.xlsx'),'--profile',str(T/'canonical_template_profile.v11.json')])
    return load_workbook(out/'project.xlsx'), json.loads((out/'project.project.json').read_bytes())


def make_pdf(pdf, pages):
    with pymupdf.open() as doc:
        for paragraphs in pages:
            page=doc.new_page(width=860,height=700)
            page.insert_font(fontname='Body',fontbuffer=pymupdf.Font('helv').buffer)
            for i,s in enumerate(paragraphs):
                page.insert_text((20,30+25*i),s,fontname='Body',fontsize=10)
        doc.save(pdf)


def test_mark_from_complete_work_item_in_original(tmp_path):
    original = ROOT/'artifacts/deliveries/batch5_20261103.v1/incoming/7161522/source.pdf'
    if not original.is_file():
        pytest.skip('local 7161522 original required')
    pdf = tmp_path/'assignment.pdf'
    with pymupdf.open(original) as source, pymupdf.open() as doc:
        doc.insert_pdf(source, from_page=3, to_page=3)
        doc.save(pdf)
    w, a = run(pdf, tmp_path/'result')
    try:
        assert (w[LV]['P4'].value, w[LV]['P4'].data_type) == ('СИП-2 3х70+1х54,6', 's')
        assert w[LV]['AB4'].value is None and w[LV]['AC4'].value is None
        fact, = [f for f in a['facts'] if f['field_key']=='conductor.mark']
        assert 'СИП2 3х70+1х54,6 Ж/Б' in fact['raw_value']
        assert fact['entity_id'] == a['routes'][0]['id']
        assert {'p1:native_text:4','p1:native_text:7'} <= {r['ref'] for r in fact['provenance']}
        assert not any('Питающий пункт не определён' in str(row) for row in w['Примечания и источники'].values)
        scope = w[LV]['H4']
        assert scope.data_type == 's' and scope.value.startswith('По заданию на проектирование:')
        assert 'Л.2 СТП - 70404' in scope.value and '0,115 км' in scope.value
        assert 'СВ-95-3' in scope.value and scope.value.endswith('сечением, указанным в объеме работ.')
        assert 'Особые требования' not in scope.value and 'Максимальная мощность' not in scope.value
        solution, = [f for f in a['facts'] if f['field_key']=='project.technical_solutions']
        assert solution['entity_id'] == 'project:doc:'+a['pdf_sha256']
        assert solution['source_role']=='assignment_work_scope'
        assert {p['ref'] for p in solution['provenance']} == {f'p1:native_text:{n}' for n in (2,4,6,7)}
    finally:
        w.close()


@pytest.mark.parametrize('extra,expected', [('table_reference',True),('second_assignment',False)])
def test_assignment_header_not_a_tep_reference(tmp_path,extra,expected):
    original = ROOT/'artifacts/deliveries/batch5_20261103.v1/incoming/7161522/source.pdf'
    if not original.is_file():
        pytest.skip('local 7161522 original required')
    pdf=tmp_path/'assignment.pdf'
    with pymupdf.open(original) as source, pymupdf.open() as doc:
        doc.insert_pdf(source,from_page=3,to_page=3)
        if extra=='table_reference':
            doc.insert_pdf(source,from_page=21,to_page=21)
        else:
            p=doc.new_page(); p.insert_font(fontname='Body',fontbuffer=pymupdf.Font('helv').buffer)
            p.insert_text((30,40),'Задание на проектирование',fontname='Body')
            p.insert_text((30,80),'9. Строительно-монтажные работы:',fontname='Body')
        doc.save(pdf)
    w,a=run(pdf,tmp_path/'book')
    try:
        assert bool(w[LV]['H4'].value) == expected
        assert w[LV]['P4'].value=='СИП-2 3х70+1х54,6'
        assert w[LV]['AB4'].value is None and w[LV]['AC4'].value is None
        if expected:
            solution, = [f for f in a['facts'] if f['field_key']=='project.technical_solutions']
            assert {p['page'] for p in solution['provenance']}=={1}
    finally:
        w.close()


def test_project_work_scope_quotes_all_five_items_and_not_table_reference(tmp_path):
    original = ROOT/'artifacts/deliveries/batch5_20261103.v1/incoming/7161382/source.pdf'
    if not original.is_file():
        pytest.skip('local 7161382 original required')
    pdf = tmp_path/'two-pages.pdf'
    with pymupdf.open(original) as src, pymupdf.open() as doc:
        for i in (3,11):
            doc.insert_pdf(src,from_page=i,to_page=i)
        doc.save(pdf)
        section = src[3].get_text().split('Строительно-монтажные работы:',1)[1].split('21.')[0]
        items = [' '.join(part.split()) for part in section.split('§') if part.strip()]
    assert len(items)==5 and items[1].startswith('Монтаж ВЩУ') and 'ИСУЭ' in items[-1]
    w,a=run(pdf,tmp_path/'out')
    try:
        cell=w[LV]['H4']
        assert cell.value=='По заданию на проектирование:\n'+'\n'.join(items) and cell.data_type=='s'
        solution, = [f for f in a['facts'] if f['field_key']=='project.technical_solutions']
        assert solution['raw_value']=='\n'.join(items) and solution['entity_id']=='project:doc:'+a['pdf_sha256']
        assert {p['ref'] for p in solution['provenance']}=={f'p1:native_text:{n}' for n in (2,4,7,8)}
        assert all(w[LV][c].value is None for c in ('P4','Q4','T4','AB4','AC4'))
    finally:
        w.close()


@pytest.mark.parametrize('case', ['named','foreign_origin','foreign_equipment','second_line','alternative','empty_bullet'])
def test_project_quote_requires_one_bound_scope(tmp_path,case):
    title='Строительство ВЛ 0,4 кВ Л.3 КТП-910'
    line='Строительство ВЛ 0,4 кВ от опоры №15 ВЛ 0,4 кВ Л.3 КТП-910.'
    if case=='foreign_origin': line=line.replace('КТП-910','КТП-9101')
    items=[line,'Монтаж щита учета.','Установить прибор учета.']
    if case=='foreign_equipment': items[1]='Монтаж щита учета на Л.3 КТП-911.'
    if case=='second_line': items.append('Строительство КЛ 6 кВ.')
    if case=='alternative': items.append('Или монтаж другого щита.')
    if case=='empty_bullet': items.append('')
    contents=[text for item in items for text in ('§',item) if text]
    pdf=tmp_path/'scope.pdf'
    make_pdf(pdf,[['Задание на проектирование объекта',title,'9.','Строительно-монтажные работы:',
                   *contents,'21.','Особые условия:']])
    w,a=run(pdf,tmp_path/'out')
    try:
        assert w[LV]['O4'].value=='ВЛ 0,4 кВ Л.3 КТП-910'
        assert w[LV]['H4'].value==('По заданию на проектирование:\n'+'\n'.join(items) if case=='named' else None)
        assert len([f for f in a['facts'] if f['field_key']=='project.technical_solutions'])==int(case=='named')
        assert all(w[LV][c].value is None for c in ('P4','Q4','T4','AB4','AC4'))
    finally:
        w.close()


@pytest.mark.parametrize('case', ['ok','inlet_only','other_station','conflicting_items','continued_alternative',
                                  'other_origin','different_design','foreign_design','inlet_elsewhere','equivalent_units','truncated_scope'])
def test_dedicated_feeder_does_not_borrow_neighbour_mark(tmp_path,case):
    title = 'Строительство ВЛ 0,4 кВ Л.12 КТП-913'
    first = title + ' отдельным фидером от КТП до участка'
    second = 'заявителя протяженностью 0,084 км (СИП2 3х35+1х54,6 Ж/Б).'
    work = [first, second]
    if case=='inlet_only': work = ['Затягивание СИП2 3х35+1х54,6 в гофротрубу (ввод в МТП).']
    if case=='other_station': work[0] = first.replace('913','914')
    if case=='other_origin': work[0] = first.replace('от КТП','от СТП')
    if case=='conflicting_items': work += ['§',first,second.replace('3х35','3х50')]
    if case=='continued_alternative': work.append('или СИП2 3х50+1х54,6.')
    pages = [['Задание на проектирование объекта',title,'9.','Строительно-монтажные работы:','§',*work,'21.','Особые условия:']]
    if case=='truncated_scope': pages[0][-2:] = ['§','Продолжение на следующем листе']
    if case in ('different_design','foreign_design','inlet_elsewhere','equivalent_units'):
        design = [first,'заявителя проводом марки (СИП-2 3х50+1х54,6) протяженностью L=81м.']
        if case=='equivalent_units': design[1] = design[1].replace('3х50','3х35').replace('81м','84м')
        if case=='foreign_design': design[0] = first.replace('913','914')
        if case=='inlet_elsewhere': design = ['Затягивание СИП-2 3х50+1х54,6 в гофротрубу (ввод в МТП).']
        pages.append(['Проектом предусматривается:', *design])
    pdf=tmp_path/'other.pdf'
    make_pdf(pdf,pages)
    w,a=run(pdf,tmp_path/'result')
    try:
        assert 'КТП-913' in w[LV]['O4'].value
        assert w[LV]['P4'].value == ('СИП-2 3х35+1х54,6' if case in ('ok','foreign_design','inlet_elsewhere','equivalent_units','truncated_scope') else None)
        if case in ('other_origin','other_station','conflicting_items','continued_alternative','truncated_scope'):
            assert w[LV]['H4'].value is None
        assert w[LV]['AB4'].value is None and w[LV]['AC4'].value is None
        if case in ('conflicting_items','different_design'):
            assert any('3х35' in str(row[1]) and '3х50' in str(row[1]) for row in w['Примечания и источники'].values)
            assert not any('Питающий пункт не определён' in str(row) for row in w['Примечания и источники'].values)
        if case=='other_origin':
            assert any('Питающий пункт не определён' in str(row) for row in w['Примечания и источники'].values)
        if case=='continued_alternative':
            assert not any('Питающий пункт не определён' in str(row) for row in w['Примечания и источники'].values)
        discrepancies=[n for n in a['notes'] if n.get('code')=='dedicated_feeder_length_disagreement']
        if case=='different_design':
            note,=discrepancies
            assert note['owner_id']==a['routes'][0]['id']
            assert '0,084 км' in note['text'] and 'L=81м.' in note['text']
            assert {r.split(':')[0] for r in note['refs']}=={'p1','p2'}
        else:
            assert not discrepancies
    finally:
        w.close()


@pytest.mark.parametrize('literal,design,expected', [
    ('СИП2 3х70\n+1х54,6',None,'СИП-2 3х70+1х54,6'),
    ('СИП2 3х70\n+1х54,6','СИП-2 3х70+1х54,6','СИП-2 3х70+1х54,6'),
    ('СИП2 3х70+1х95+2х25',None,'СИП-2 3х70+1х95+2х25'),
    ('СИП2 3х70+1х50','СИП-2 3х70+1х54',None),
    ('СИП4 4х16',None,'СИП-4 4х16'),
    ('СИП2 3х70',None,None), ('СИП2 3х70+1х54',None,None),
    ('СИП2 3х70+1х54','СИП-2 3х70+1х54,6',None),
    ('СИП2 3х70+1х50 или СИП2 3х95+1х70',None,None),
])
def test_dedicated_feeder_core_groups(tmp_path,literal,design,expected):
    title='Строительство ВЛ 0,4 кВ Л.7 КТП-824'
    owner=title+' отдельным фидером от КТП до участка'
    work=f'заявителя протяженностью 0,1 км ({literal} Ж/Б).'
    pages=[['Задание на проектирование объекта',title,'9.','Строительно-монтажные работы:','§',
            owner,*work.splitlines(),'21.','Особые условия:']]
    if design:
        pages.append(['Проектом предусматривается:', owner,
                      f'заявителя проводом марки ({design}) протяженностью L=100м.'])
    pdf=tmp_path/'assignment.pdf'; make_pdf(pdf,pages)
    w,a=run(pdf,tmp_path/'book')
    try:
        assert w[LV]['P4'].value==expected
        assert w[LV]['AB4'].value is None and w[LV]['AC4'].value is None
        rows=list(w['Примечания и источники'].values)
        assert not any('Питающий пункт не определён' in str(r[2]) for r in rows)
        facts=[f for f in a['facts'] if f['field_key']=='conductor.mark']
        reading=literal.replace('\n',' ')
        if expected:
            f,=facts
            assert reading in f['raw_value'] and f['entity_id']==a['routes'][0]['id']
        else:
            assert not facts
            assert any(reading in str(r[1]) and 'марки' in str(r[2]).lower() and 'КТП-824' in str(r[0]) for r in rows)
            assert not any('Марка основного провода указана' in str(r[2]) for r in rows)
    finally:
        w.close()
