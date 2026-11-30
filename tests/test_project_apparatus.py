"""Acceptance of the apparatus appendix against a real source PDF, not a review."""
import os
from pathlib import Path
import hashlib
import json
from contextlib import closing

import pytest
from openpyxl import load_workbook

from ai36_pdf.cli import main

TEMPLATES = Path(__file__).resolve().parents[1] / 'artifacts/templates'


def test_optional_real_7161761_keeps_quantities_and_local_support_scope(tmp_path):
    source = os.environ.get('AI36_PROJECT_FACTS_PDF')
    if not source:
        pytest.skip('set AI36_PROJECT_FACTS_PDF to the original 7161761 PDF')
    out = tmp_path/'run'
    args = ['run','--project','--pdf',source,'--without-llm','--pdf-only',
            '--template',str(TEMPLATES/'canonical_blank.v11.xlsx'),
            '--profile',str(TEMPLATES/'canonical_template_profile.v11.json'), '--output',str(out)]
    assert main(args)==0
    with closing(load_workbook(out/'project.xlsx')) as book:
        ws = book['Ведомость аппаратов']
        rows = {r[2].value:r for r in list(ws.rows)[1:] if r[2].value}
        assert len(rows)==5
        switch = rows['РЛНД-1-10- IV /400 УХЛ1']
        assert switch[3].value==2 and switch[3].data_type=='n'
        assert switch[4].value=='1, 14' and 'по одному' in str(switch[5].value)
        assert switch[6].value=='ВЛ-6-10кВ' and '28' in str(switch[7].value)
        for mark, count in [('ОПН-10/12/10/650 УХЛ1',1),
                            ('Ограничитель перенапряжения OPN 2 35-150 ПСК',6), ('см. листы 12',14), ('см. лист 13',5)]:
            row = rows[mark]
            assert row[3].value==count and row[3].data_type=='n'
            assert 'по одному' not in str(row[5].value)
        assert all(book[s]['Q5'].value is None for s in ('ВЛ-0,4кВ','ВЛ-6-10кВ'))
        facts = list(book['Характеристики проекта'].values)[1:]
        teps = [r for r in facts if r[1]=='Марка провода по ТЭП' and 'ģ' in str(r[4])]
        assert len(teps)==2 and all(r[2] is None and 'требуется сверка' in str(r[7]) for r in teps)
        group = [r for r in facts if 'УА20-1Н' in str(r[0]) and '(опоры 2, 8)' in str(r[0])]
        assert {r[1]:r[2] for r in group}=={'Марка опоры':'УА20-1Н', 'Количество опор по марке':2,
                                            'Количество стоек на одну опору':3, 'Угол по ведомости':None}
        posts, = [r for r in group if r[1]=='Количество стоек на одну опору']
        assert posts[3]=='шт' and 'На каждую указанную опору' in str(posts[7])
        assert 'Угловая трехстоечная' in str(posts[4]) and '28' in str(posts[6])
        lengths = [r[2] for r in facts if r[1]=='Длина провода по ТЭП']
        assert len(lengths)==2 and set(lengths)=={295,655}
    audit = json.loads((out/'project.project.json').read_bytes())
    report = json.loads((out/'project_report.json').read_bytes())
    assert report['apparatus_ledger_rows']==5 and report['apparatus_rows_with_local_distribution']==1
    assert len(audit['apparatus_ledger']['tables'])==2
    assert all(row['source_refs'] and row['cell_bboxes']['count']['bbox_pt'] for row in audit['apparatus_ledger']['rows'])
    assert report['pdf_sha256']==hashlib.sha256(Path(source).read_bytes()).hexdigest()
    actual = out/'project.xlsx'
    before = actual.stat().st_mtime_ns
    assert main(args+['--resume'])==0 and actual.stat().st_mtime_ns==before
