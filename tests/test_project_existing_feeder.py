"""The origin feeder and the new branch are different physical objects."""
import json
import os
from pathlib import Path

import pytest
from openpyxl import load_workbook
from ai36_pdf.cli import main

ROOT = Path(__file__).resolve().parents[1]
T = ROOT/'artifacts/templates'
HV, LV = 'ВЛ-6-10кВ', 'ВЛ-0,4кВ'


@pytest.mark.parametrize('case', ['conflict', 'same_station', 'different_feeder', 'different_voltage',
                                  'other_section', 'other_page', 'no_assignment'])
def test_assignment_note_compares_only_two_related_sections(case):
    from ai36_pdf.project_existing_feeder import assignment_supply_notes

    heading = 'Задание на проектирование' if case != 'no_assignment' else 'Ведомость'
    station = '«Утёс»' if case == 'same_station' else '«Речная»'
    number = 18 if case == 'different_feeder' else 9
    kv = 10 if case == 'different_voltage' else 6
    indicator = f'ВЛ {kv} кВ ф.{number} ПС {station}'
    clause = 'Строительство ВЛ 6 кВ от существующей опоры №24 ВЛ 6 кВ ф.9 ПС «Утёс» до КТП №17'
    parts = [heading, '4.\nОсновные технико-экономические показатели объекта:',
             ('5.\nПрочее:\n' if case == 'other_section' else '') + indicator,
             '8.\nСтроительно-монтажные работы:', clause]
    idx = {str(i): dict(method='native_text', page=2 if i == 4 and case == 'other_page' else 1,
                        text=text, box=[10, i*30, 700, i*30+20]) for i,text in enumerate(parts)}
    route = dict(scope='explicit_statement', sheet=HV, source_clauses=[clause],
                 source_spans=[dict(ref='4', start_line=0, end_line_exclusive=1)])
    result = list(assignment_supply_notes([route], idx))
    if case == 'conflict':
        note, = result
        assert [(v['ref'],v['quote']) for v in note['readings']] == [
            ('2', indicator), ('4', 'существующей опоры №24 ВЛ 6 кВ ф.9 ПС «Утёс»')]
    else:
        assert result == []


def _run(pdf, out):
    main(['run','--project','--pdf-only','--without-llm','--pdf',str(pdf),'--output',str(out),
          '--template',str(T/'canonical_blank.v11.xlsx'),'--profile',str(T/'canonical_template_profile.v11.json')])
    return load_workbook(out/'project.xlsx'), json.loads((out/'project.project.json').read_bytes())


@pytest.mark.parametrize('plan', [True, False])
def test_branch_header_reports_existing_feeder_not_disputed_pole(tmp_path, plan):
    fitz = pytest.importorskip('pymupdf')
    path = Path(os.environ.get('AI36_PROJECT_FACTS_PDF') or ROOT/'artifacts/deliveries/batch5_20261103.v1/incoming/7161761/source.pdf')
    if not path.exists():
        pytest.skip('original 7161761 required')
    pdf = tmp_path/'renumbered.pdf'
    with fitz.open(path) as original, fitz.open() as subset:
        for n in ([8,13,28] if plan else [8,13]):
            subset.insert_pdf(original, from_page=n-1,to_page=n-1)
        subset.save(pdf)
    w,a = _run(pdf,tmp_path/'out')
    try:
        # Both start-pole readings survive. Neither is needed to identify the feeder.
        assert all(r['start'] is None for r in a['routes'] if r['sheet']==HV)
        assert all(w[LV][c].value is None for c in ('I4','J4','K4'))
        assert all(w[HV][c].value is None for c in ('J4','AB4','AC4'))
        assert (w[HV]['I4'].value,w[HV]['K4'].value) == (('ВЛ',10) if plan else (None,None))
        # The disagreement is already present within the assignment. It must
        # be visible even when no independent pole label survived extraction.
        note, = [n for n in a['notes'] if n.get('code') == 'assignment_supply_disagreement']
        assert 'ПС Апастово ВКЛ 10 кВ ф.13 ПС Апастово' in note['text']
        assert 'ВЛ 10 кВ ф.13 ПС Каратун' in note['text']
        assert {'p1:native_text:7','p1:native_text:8'} <= set(note['refs'])
        assert {ref.split(':')[0] for ref in note['refs']} == {'p1'}
        assert any(r[1] == note['text'] and 'Центр питания' in str(r[2]) and r[3] == 'Страницы PDF: 1'
                   for r in w['Примечания и источники'].values)
        if plan:
            feeder, = a['existing_feeders']
            facts = [f for f in a['facts'] if f['entity_id']==feeder['id']]
            assert {f['field_key'] for f in facts} == {'line.existing_kind','line.existing_voltage_kv'}
            assert len(facts)==2 and w[HV]['K4'].data_type=='n'
            assert all(f['entity_id'] != r['id'] for f in facts for r in a['routes'])
            assert any(r['id'] in feeder['route_ids'] and r['sheet']==HV for r in a['routes'])
            assert all({p['page'] for p in f['provenance']} == {1,3} for f in facts)
            assert any(row[1]=='Существующий питающий фидер' for row in w['Объекты проекта'].values)
    finally:
        w.close()


@pytest.mark.parametrize('case',['ok','other_station','other_feeder','other_voltage','unrated_origin','planned_pole','different_status_same_section','label_only','mixed_label','two_label_voltages'])
def test_existing_feeder_needs_two_independent_scoped_readings(tmp_path,case):
    fitz = pytest.importorskip('pymupdf')
    clause = 'Строительство ВЛ 6 кВ от существующей опоры №24 ВЛ 6 кВ ф.7 ПС «Озеро» до проектируемой КТП №17'
    label = 'сущ. оп. 25 ВЛ-6кВ ф.7 ПС «Озеро»'
    label = {'other_station':label.replace('Озеро','Река'),'other_feeder':label.replace('ф.7','ф.17'),
             'other_voltage':label.replace('6кВ','10кВ'), 'mixed_label':label+' или ПС «Река»'}.get(case,label)
    first = [clause]
    if case=='unrated_origin': first = [clause.replace('№24 ВЛ 6 кВ','№24')]
    if case=='planned_pole': first = [clause.replace('существующей','проектируемой')]
    if case=='different_status_same_section': first.append(clause.replace('существующей','проектируемой'))
    if case=='label_only': first = ['Строительство ВЛ 6 кВ ф.7 ПС «Озеро»']
    second = [label] + ([label.replace('6кВ','10кВ')] if case=='two_label_voltages' else [])
    pdf=tmp_path/'other.pdf'
    with fitz.open() as doc:
        for texts in (first,second):
            p=doc.new_page(width=950,height=260)
            p.insert_font(fontname='Fixture',fontbuffer=fitz.Font('helv').buffer)
            for i,text in enumerate(texts):
                p.insert_text((20,40+i*65),text,fontname='Fixture',fontsize=10)
        doc.save(pdf)
    w,a=_run(pdf,tmp_path/'out')
    try:
        assert any(r['sheet']==HV for r in a['routes'])
        assert (w[HV]['I4'].value,w[HV]['K4'].value)==(('ВЛ',6) if case=='ok' else (None,None))
        assert w[HV]['J4'].value is None
    finally:
        w.close()
