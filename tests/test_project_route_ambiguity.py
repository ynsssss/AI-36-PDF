"""End-to-end: never select one supply or cable total from an ambiguous clause."""
import json
from pathlib import Path

import pytest
from openpyxl import load_workbook
from ai36_pdf.cli import main


def test_ambiguous_supplies_and_parallel_cable_length(tmp_path):
    pdf = pytest.importorskip('pymupdf')
    supplies = ['КТП-31 и КТП-32', 'КТП-31/32', 'КТП-31, 32', 'КТП-31, КТП-32']
    statements = [f'Строительство ВЛ 0,4 кВ Л.{i} {s}; длина трассы: 91 м' for i,s in enumerate(supplies, 1)]
    statements += ['Строительство КЛ 0,4 кВ Л.5 КТП-33; протяженностью по трассе 10 м; длина кабеля: 8 м в 3 нитки',
                   'Строительство КЛ 0,4 кВ Л.5 КТП-34; длина кабеля: 18 м']
    src = tmp_path/'input.pdf'; out = tmp_path/'project.xlsx'
    with pdf.open() as d:
        page = d.new_page(width=1100,height=500)
        page.insert_font(fontname='FixtureUnicode',fontbuffer=pdf.Font('helv').buffer)
        for i, line in enumerate(statements):
            page.insert_text((20,30+i*30),line,fontname='FixtureUnicode',fontsize=10)
        d.save(src)
    t = Path('artifacts/templates')
    assert main(['project-book','--pdf',str(src),'--template',str(t/'canonical_blank.v10.xlsx'),
                 '--profile',str(t/'canonical_template_profile.v10.json'),'--output',str(out)]) == 0
    a = json.loads(out.with_suffix('.project.json').read_bytes())
    assert [r['supply'] for r in a['routes']] == ['КТП-33','КТП-34']
    with out.open('rb') as f:
        w = load_workbook(f)
        try:
            s = w['КЛ-0,4кВ']; assert (s['S3'].value,s['S3'].data_type) == (.010,'n')
            assert s['T3'].value is None and (s['T4'].value,s['T4'].data_type)==(.018,'n')
            notes=[tuple(map(str,row)) for row in list(w['Примечания и источники'].values)[1:]]
            for line in statements[:4]: assert any(line in row[1] and row[0]=='Проект' and '1' in row[3] for row in notes)
            assert any('8 м в 3 нитки' in row[1] and 'КТП-33' in row[0] for row in notes)
        finally: w.close()
