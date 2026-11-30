import json

from ai36_pdf.notes import collect_notes

SHA='a'*64


def collect(records):
    return collect_notes({'document':{'sha256':SHA}},{'document':{'sha256':SHA}},
        {'engineering_issues':records},{})


def test_notes_explain_uncertainty_in_russian_not_only_machine_codes():
    notes=collect([{'page':12,'block_indices':[4],'code':'parent_unresolved','raw_text':'Зажим PA25 — 4 шт'}])
    assert 'Не установлено, к какой опоре' in notes[0]['text']
    assert 'Стр. 12' in notes[0]['text']
    assert 'Зажим PA25 — 4 шт' in notes[0]['text']
    assert 'Причина: parent_unresolved' not in notes[0]['text']


def test_same_position_is_readable_once_with_all_reasons_and_ids(tmp_path):
    from test_notes_mapping import setup_profile,mapped
    records=[{'page':12,'block_indices':[4],'code':code,'source_id':sid,'raw_text':'PA25 — ? шт'}
        for code,sid in [('parent_unresolved','SOURCE-A'),('quantity_unresolved','SOURCE-B')]]
    notes=collect(records)
    assert len(notes)==2
    assert len({n['text'] for n in notes})==1
    _,_,profile=setup_profile(tmp_path)
    result=mapped(profile,notes)
    value=result['writes'][0]['value']
    assert value.count('PA25 — ? шт')==1
    assert 'Не установлено, к какой опоре' in value and 'Количество не подтверждено' in value
    assert 'SOURCE-A' in value and 'SOURCE-B' in value
    assert len(result['notes_coverage'])==2


def test_material_payload_is_human_readable_and_raw_audit_is_unchanged():
    raw=json.dumps({'schema_version':'1.0.0','parent_entity_id':None,'items':[
        {'mark_raw':'PA25','quantity':4,'unit':'шт','status':'quantity_conflict'}]},ensure_ascii=False)
    notes=collect([{'page':12,'block_indices':[4],'code':'quantity_conflict','raw_text':raw}])
    assert notes[0]['raw_text']==raw
    assert 'schema_version' not in notes[0]['text']
    assert 'PA25' in notes[0]['text'] and '4' in notes[0]['text'] and 'шт' in notes[0]['text']


def test_readable_layout_is_registered_and_preserves_engineering_capacity(tmp_path):
    from test_notes_mapping import setup_profile
    from ai36_pdf.template import derive_blank_template
    from ai36_pdf.validation import require_valid
    from openpyxl import load_workbook
    source,_,_=setup_profile(tmp_path)
    destination=tmp_path/'readable.xlsx'
    profile=derive_blank_template(source,destination,notes_sheets=['S'],notes_capacity=3,
                                  notes_layout='source_rows')
    require_valid('template_profile',profile)
    sheet=profile['sheets']['S']
    assert sheet['notes']['entry_layout']=='source_rows'
    assert sheet['notes']['engineering_body_end_row']==9
    assert 'A10' not in sheet['allowed_write_cells'] and 'B10' in sheet['allowed_write_cells']
    with_book=load_workbook(destination)
    try:
        assert with_book['S'].row_dimensions[10].height==96
        assert with_book['S']['A1'].value=='№'
        assert with_book['Untouched']['B2'].value=='Header'
    finally:
        with_book.close()


def test_document_notes_use_separate_readable_rows_when_registered(tmp_path):
    from test_notes_mapping import setup_profile,mapped
    notes=collect([{'page':12,'block_indices':[4],'code':'parent_unresolved','raw_text':'PA25 — 4 шт'},
                   {'page':12,'block_indices':[5],'code':'quantity_unresolved','raw_text':'F207 — ? шт'}])
    _,_,profile=setup_profile(tmp_path)
    profile['sheets']['S']['notes']['entry_layout']='source_rows'
    result=mapped(profile,notes)
    assert len(result['writes'])==2
    assert {w['cell'] for w in result['writes']}=={'B10','B11'}
    assert all(len(c['targets'])==1 for c in result['notes_coverage'])
    assert all(w['row_entity_id'] is None for w in result['writes'])


def test_rejected_discovery_payload_is_labelled_and_formatted_for_humans():
    from test_notes_review_closure import discovery_fixture
    extracted,artifact=discovery_fixture()
    artifact['rejected_items']=[{'item':{'entity_type':'support','entity_label':'№5','field_key':'support.drawing_label',
        'raw_value':'№5','unit':None,'evidence_refs':['p1:native_text:0']},'reason':'Visual reading is №3'}]
    notes=collect_notes(extracted,{'document':{'sha256':SHA}},{'discovery':artifact},{})
    value=notes[0]['text']
    assert 'Отклонённое предложение' in value and 'НЕ подтверждённый факт' in value
    assert 'Метка опоры' in value and '№5' in value and '№3' in value
    assert '"entity_type"' not in value and '"raw_value"' not in value
