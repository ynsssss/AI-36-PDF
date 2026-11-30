"""Generated native PDF, not a claim of real-project cable acceptance."""
import json
from pathlib import Path

import pytest
from openpyxl import load_workbook

from ai36_pdf.cli import main


def sample(path):
    pdf = pytest.importorskip('pymupdf')
    doc = pdf.open()
    def text(p, x, y, value):
        # Embed MuPDF's own font with Unicode mapping; no host font dependency.
        p.insert_font(fontname='FixtureUnicode', fontbuffer=pdf.Font('helv').buffer)
        p.insert_text((x,y), value, fontname='FixtureUnicode', fontsize=9)
    p = doc.new_page(width=820,height=490)
    for i,s in enumerate(['Синтетическое испытание. Проектные решения.',
            'Вынос ВЛ 0,4 кВ Л.1 КТП-31 проводом марки СИП-4 2х16',
            'Строительство ВЛ 10 кВ ф.7 ПС Восточная проводом марки СИП-3 1х50',
            'Питание от КЛ 6 кВ Л.9 КТП-99',
            'Вариант КЛ 6 кВ Л.2 КТП-81, длина кабеля 900 м']): text(p,25,45+i*30,s)
    p = doc.new_page(width=820,height=490)
    text(p,25,30,'Кабельный журнал. Участки проектируемой сети')
    rows=[['Участок линии','Вид работ','Марка кабеля','Длина трассы, м','Длина кабеля, м'],
          ['КЛ 0,4 кВ Л.1 КТП-31','Реконструкция','АВБбШв 4х95','118','125'],
          ['КЛ 0,4 кВ Л.1 КТП-32','Капитальный ремонт','ВБШв 4х70','73','80'],
          ['КЛ 6 кВ ф.2 КТП-81','Переустройство','АПвПу2г 1х240/25','309','340'],
          ['КЛ 10 кВ ф.2 КТП-81','Вынос','АПвПу2г 1х150/25','61','67'],
          ['КЛ 6 кВ ф.3 КТП-82','Демонтаж','АПвПу 3х70','150','158']]
    x=[20,200,350,510,650,790]; y=[50+30*i for i in range(len(rows)+1)]
    for xx in x: p.draw_line((xx,y[0]), (xx,y[-1]))
    for yy in y: p.draw_line((x[0],yy),(x[-1],yy))
    for i,row in enumerate(rows):
        for j,v in enumerate(row):text(p,x[j]+3,y[i]+18,v)
    doc.save(path);doc.close()


def test_all_sheets_and_circuit_ownership(tmp_path):
    src=tmp_path/'journal.pdf'; sample(src); output=tmp_path/'project.xlsx'; tmpl=Path('artifacts/templates')
    assert main(['project-book','--pdf',str(src),'--template',str(tmpl/'canonical_blank.v10.xlsx'),
                 '--profile',str(tmpl/'canonical_template_profile.v10.json'),'--output',str(output)])==0
    with output.with_suffix('.project.json').open() as f: audit=json.load(f)
    assert len(audit['routes'])==6
    w=load_workbook(output)
    try:
        assert w['ВЛ-0,4кВ']['P4'].value=='СИП-4 2х16'
        assert w['ВЛ-6-10кВ']['P5'].value=='СИП-3 1х50'
        for sheet, expected in [('КЛ-0,4кВ',[(31,'АВБбШв 4х95',0.4,.118,.125),(32,'ВБШв 4х70',0.4,.073,.080)]),
                                ('КЛ-6-10кВ',[(81,'АПвПу2г 1х240/25',6,.309,.340),(81,'АПвПу2г 1х150/25',10,.061,.067)])]:
            for i,(s,m,v,r,c) in enumerate(expected,3):
                ws=w[sheet]; assert ws[f'N{i}'].value.endswith(f'КТП-{s}')
                assert [ws[f'{col}{i}'].value for col in 'ORST']==[m,v,r,c]
                assert all(ws[f'{col}{i}'].data_type=='n' for col in 'RST')
        assert any('Демонтаж' in str(row) for row in w['Примечания и источники'].values)
    finally: w.close()
