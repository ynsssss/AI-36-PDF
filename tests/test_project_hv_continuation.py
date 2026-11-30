"""Synthetic three-feeder source. Second and third routes must not be Notes-only."""
import json
from pathlib import Path

from openpyxl import load_workbook
import pytest
from ai36_pdf.cli import main


def test_three_high_voltage_routes_reach_excel(tmp_path):
    pdf=pytest.importorskip('pymupdf'); src=tmp_path/'three.pdf'; out=tmp_path/'three.xlsx'
    owners=[('ф.1 ПС Южная',50,21),('ф.1 ПС Северная',70,32),('ф.3 ПС Восточная',95,43)]
    with pdf.open() as doc:
        for owner,area,length in owners:
            p=doc.new_page(width=1100,height=230)
            p.insert_font(fontname='FixtureUnicode',fontbuffer=pdf.Font('helv').buffer)
            line=f'Строительство ВЛ 10 кВ {owner} проводом марки СИП-3 1х{area}; длина трассы: {length} м'
            p.insert_text((20,40),line,fontname='FixtureUnicode')
        doc.save(src)
    t=Path('artifacts/templates'); assert main(['project-book','--pdf',str(src),'--template',str(t/'canonical_blank.v10.xlsx'),'--profile',str(t/'canonical_template_profile.v10.json'),'--output',str(out)])==0
    a=json.loads(out.with_suffix('.project.json').read_bytes()); assert len(a['routes'])==3
    w=load_workbook(out)
    try:
        s=w['ВЛ-6-10кВ']; assert s['O4'].value.endswith(owners[0][0]) and s['P5'].value=='СИП-3 1х50' and (s['AB4'].value,s['AB4'].data_type)==(.021,'n')
        assert 'Участки ВЛ 6–10 кВ' in w.sheetnames
        cont=w['Участки ВЛ 6–10 кВ']; assert cont.max_row==3
        for row,(owner,area,length) in enumerate(owners[1:],2):
            assert cont[f'A{row}'].value.endswith(owner) and cont[f'C{row}'].value==owner.split(' ',1)[1]
            assert (cont[f'D{row}'].value,cont[f'D{row}'].data_type)==(10,'n')
            assert cont[f'E{row}'].value==f'СИП-3 1х{area}' and (cont[f'F{row}'].value,cont[f'F{row}'].data_type)==(length/1000,'n')
            assert str(row) in cont[f'G{row}'].value
            hits=[z for z in a['continuation_writes'] if z['cell']==f'F{row}']; z,=hits
            assert z['entity_id']==a['routes'][row-1]['id'] and z['field_key']=='length.route_km' and z['provenance'][0]['page']==row
    finally: w.close()
