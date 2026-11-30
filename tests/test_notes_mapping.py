"""Notes are representations, never releases of disputed engineering facts."""
import copy

import pytest
from openpyxl import Workbook, load_workbook

from ai36_pdf.mapping import map_structured_facts
from ai36_pdf.template import derive_blank_template, export_workbook


def setup_profile(tmp_path, capacity=3):
    source=tmp_path/'source.xlsx'
    wb=Workbook(); ws=wb.active; ws.title='S'
    ws['A1']='№'; ws.merge_cells('A1:A3'); ws.cell(9,1).number_format='0'
    other=wb.create_sheet('Untouched'); other['B2']='Header'
    wb.save(source); wb.close()
    blank=tmp_path/'blank.xlsx'
    profile=derive_blank_template(source,blank,notes_sheets=['S'],notes_capacity=capacity)
    return source,blank,profile


def note(identifier='one', parent=None, text='Исходное: 2/4,0; причина: составное количество; стр. 2'):
    return dict(note_id=identifier,source_id='source:'+identifier,document_sha256='a'*64,
        reason='quantity_unresolved',raw_text='2/4,0',text=text,parent_entity_id=parent,
        evidence_refs=[{'page':2,'block_indices':[1,2]}])


def mapped(profile,notes):
    facts={'document':{'sha256':'a'*64},'entities':[{'entity_id':'support:7','entity_type':'support'}],'facts':[]}
    return map_structured_facts(facts,profile,bindings=[],row_entities={'S':{'4':'support:7'}},
                                notes=notes,note_sheet='S')


def test_registered_notes_append_and_normal_export_readback(tmp_path):
    source,blank,profile=setup_profile(tmp_path)
    assert profile['sheets']['S']['header_paths']['B']=='Примечания'
    assert profile['sheets']['S']['notes']['document_rows']==[10,11,12]
    assert 'A10' not in profile['sheets']['S']['allowed_write_cells']
    original=load_workbook(source); registered=load_workbook(blank)
    assert registered['S']['A1'].value==original['S']['A1'].value
    assert set(map(str,original['S'].merged_cells)) <= set(map(str,registered['S'].merged_cells))
    assert registered['Untouched']['B2'].value=='Header'
    original.close(); registered.close()
    notes=[note('one','support:7'),note('two','support:7'),note('unknown')]
    result=mapped(profile,notes)
    assert len(result['writes'])==2
    assert {w['cell'] for w in result['writes']}=={'B4','B10'}
    assert all(w['field_key']=='review.notes' for w in result['writes'])
    assert all(c['representation_status']=='represented_in_notes' for c in result['notes_coverage'])
    assert all(c.get('engineering_status') is None for c in result['notes_coverage'])
    before=copy.deepcopy(notes)
    assert mapped(profile,notes)==result and notes==before
    output=tmp_path/'output.xlsx'
    export_workbook(blank,output,profile,writes=result['writes'])
    wb=load_workbook(output)
    assert '2/4,0' in wb['S']['B4'].value and '2/4,0' in wb['S']['B10'].value
    assert all(wb['S'].cell(10,c).value is None for c in range(1,2))
    assert len(result['mapping_trace'])==2
    assert next(t for t in result['mapping_trace'] if t['cell']=='B10')['row_role']=='document_notes'
    wb.close()


def test_notes_empty_and_foreign_identity_guard(tmp_path):
    _,_,profile=setup_profile(tmp_path)
    assert mapped(profile,[])['writes']==[]
    foreign=note(); foreign['document_sha256']='b'*64
    with pytest.raises(ValueError,match='document'):
        mapped(profile,[foreign])
    with pytest.raises(ValueError,match='parent'):
        mapped(profile,[note(parent='support:foreign')])


def test_long_notes_split_without_losing_text_and_fail_on_capacity(tmp_path):
    _,_,profile=setup_profile(tmp_path,capacity=3)
    text='Сырой текст 😀\n'*6000
    result=mapped(profile,[note(text=text)])
    chunks=[w['value'] for w in result['writes']]
    assert len(chunks)>1 and ''.join(chunks)==text
    assert all(len(c.encode('utf-16-le'))//2<=32767 for c in chunks)
    profile['sheets']['S']['notes']['document_rows']=[10]
    with pytest.raises(ValueError,match='capacity'):
        mapped(profile,[note(text=text)])


def test_missing_registered_notes_and_existing_target_collision_refused(tmp_path):
    _,_,profile=setup_profile(tmp_path)
    del profile['sheets']['S']['notes']
    with pytest.raises(ValueError,match='registered'):
        mapped(profile,[note()])
