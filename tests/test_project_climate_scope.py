"""A table identifies an assignment, not necessarily a particular circuit."""
import json
from pathlib import Path

import pymupdf
import pytest
from openpyxl import load_workbook
from ai36_pdf.cli import main

ROOT = Path(__file__).resolve().parents[1]
ROLES = {'project.ice_district', 'project.wind_district'}


def book(pdf, out):
    t = ROOT/'artifacts/templates'
    main(['run','--project','--pdf-only','--without-llm','--pdf',str(pdf),'--output',str(out),
          '--template',str(t/'canonical_blank.v11.xlsx'),'--profile',str(t/'canonical_template_profile.v11.json')])
    return load_workbook(out/'project.xlsx'), json.loads((out/'project.project.json').read_bytes())


def test_numbered_table_in_original_does_not_name_a_route(tmp_path):
    original = ROOT/'artifacts/deliveries/batch5_20261103.v1/incoming/7161522/source.pdf'
    if not original.is_file():
        pytest.skip('local 7161522 original required')
    pdf = tmp_path/'pages.pdf'
    with pymupdf.open(original) as src, pymupdf.open() as doc:
        for i in (3,21):
            doc.insert_pdf(src, from_page=i, to_page=i)
        doc.save(pdf)
    w,a = book(pdf,tmp_path/'result')
    try:
        facts = [f for f in a['project_facts'] if f['role'] in ROLES]
        assert {f['role']:f['value'] for f in facts} == {'project.ice_district':3,'project.wind_district':2}
        assert len(facts)==2 and all('2026/ПС/Т599' in f['owner'] and f['sheet'] is None for f in facts)
        assert all({'p2:ocr:4','p2:ocr:5','p2:ocr:26','p2:ocr:27','p2:ocr:28'} <= set(f['refs']) for f in facts)
        rows = [r for r in w['Характеристики проекта'].rows if r[0].value==facts[0]['owner']]
        assert [(r[2].value,r[2].data_type) for r in rows]==[(3,'n'),(2,'n')]
        assert all(w['ВЛ-0,4кВ'][c].value is None for c in ('L4','M4','AT4','AU4'))
    finally:
        w.close()


@pytest.mark.parametrize('case', ['different_tables','same_table','outside_grid','no_id'])
def test_climate_scopes_in_saved_workbook(tmp_path, case):
    header = ('Наименование характеристики','Показатель характеристики')
    assignment = 'Задание на проектирование'
    label = 'Район климатических условий по гололеду/ветру'
    keys = ['2024/ТУ/Д74','2024/ТУ/Д741']
    pdf = tmp_path/'test.pdf'
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_font(fontname='Body',fontbuffer=pymupdf.Font('helv').buffer)
        for i,key in enumerate(keys if case=='different_tables' else keys[:1]):
            top = 40 + i*220
            rows = [header,(assignment,key if case!='no_id' else 'не определено'),(label,'4/1' if i else '3/2')]
            if case=='same_table':
                rows += [(label,'4/2')]
            for col,x in enumerate((54,370)):
                for j,row in enumerate(rows):
                    page.insert_text((x,top+25+40*j),row[col],fontname='Body',fontsize=10)
            height = len(rows) - (case=='outside_grid')
            for j in range(height+1):
                page.draw_line((40,top+40*j),(545,top+40*j))
            for x in (40,350,545):
                page.draw_line((x,top),(x,top+40*height))
        doc.save(pdf)
    w,a = book(pdf,tmp_path/'out')
    try:
        rows = [r for r in w['Характеристики проекта'].values if r[1] in ('Район по гололёду','Район по ветру')]
        assert all(r[5] is None for r in rows) and not any(f['field_key'] in ROLES for f in a['writes'])
        if case=='different_tables':
            assert [(r[0].split('№')[1].split()[0],r[2]) for r in rows]==[(keys[0],3),(keys[0],2),(keys[1],4),(keys[1],1)]
        elif case=='same_table':
            assert len(rows)==3 and [r[2] for r in rows if r[1]=='Район по ветру']==[2]
            assert all(r[2] is None and 'Разночтение' in r[7] for r in rows if r[1]=='Район по гололёду')
        else:
            assert [r[2] for r in rows]==[3,2] and all('№' not in r[0] and keys[0] not in r[4] for r in rows)
    finally:
        w.close()
