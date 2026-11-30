from pathlib import Path

import pytest
from openpyxl import load_workbook
from ai36_pdf.cli import main


@pytest.mark.parametrize('command', ['complete-cable','project-book'])
@pytest.mark.parametrize('mark',['не указана','уточнить','АВБбШв 4х95 или 4х120','АВБбШв 4х95 2 шт','АПвПу2г 1х240/25',
                                 'АВБбШв 4х95 (или 4х120)','АВБбШв 4х95 или 4х120, 2 нитки'])
def test_mark_does_not_take_the_two_lengths_with_it(tmp_path,command,mark):
    pdf=pytest.importorskip('pymupdf'); p=tmp_path/'input.pdf'; out=tmp_path/'out.xlsx'
    if command=='complete-cable':
        text=f'Проектируемая КЛ 6 кВ\nМарка кабеля: {mark}\nПротяженность по трассе: 180 м\nПротяженность кабеля: 195 м'
    else:
        text=f'Строительство КЛ 6 кВ ф.2 КТП-71; марка кабеля: {mark}; длина трассы: 180 м; длина кабеля: 195 м'
    with pdf.open() as d:
        page=d.new_page(width=1000,height=300);page.insert_font(fontname='FixtureUnicode',fontbuffer=pdf.Font('helv').buffer);page.insert_text((60,95),text,fontname='FixtureUnicode',fontsize=10)
        page.insert_text((60,230),'Пояснение к документу. Проектные решения приведены в технической части.',fontname='FixtureUnicode',fontsize=10);d.save(p)
    t=Path('artifacts/templates'); args=[command,'--pdf',str(p),'--template',str(t/'canonical_blank.v10.xlsx'),'--profile',str(t/'canonical_template_profile.v10.json'),'--output',str(out)]
    if command=='complete-cable':args+=['--sheet','КЛ-6-10кВ']
    assert main(args)==0;w=load_workbook(out)
    try:
        s=w['КЛ-6-10кВ'];valid=mark=='АПвПу2г 1х240/25';assert s['O3'].value==(mark if valid else None)
        assert [(s[a].value,s[a].data_type) for a in ['R3','S3','T3']]==[(6,'n'),(.180,'n'),(.195,'n')]
        if not valid:assert any(mark in str(row[1]) and '1' in str(row[3]) for row in list(w['Примечания и источники'].values)[1:])
    finally:w.close()
