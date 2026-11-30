import copy
import json
from pathlib import Path
import pytest

from ai36_pdf.contracts import Candidate, FactGroup, Provenance, build_extracted_document
from ai36_pdf.structured_facts import build_structured_facts
from ai36_pdf.mapping import map_structured_facts


def fixture():
    entity='support:plan:1'
    doc=build_extracted_document(path='source.pdf',sha256='a'*64,page_count=1,pages=[
        {'page':1,'native_text':{'status':'usable','engine':'PyMuPDF','blocks':[
            {'text':'Поддерживающий зажим A1; 999 шт. общий итог; по плану A1-2'}]}}])
    value=json.dumps({'parent_entity_id':entity,'items':[{'mark_raw':'A1','quantity':2,'unit':'шт'}]})
    proof=Provenance('a'*64,1,None,'direct_text','PyMuPDF',{},None)
    candidate=Candidate(value,value,None,'text','document_text',(proof,),None,None)
    group=FactGroup('support.other_materials',entity,(candidate,),'selected',
        rule_id='test.plan',selected_candidate_index=0)
    facts=build_structured_facts(doc,[group])
    profile=json.loads((Path(__file__).resolve().parents[1]/'artifacts/templates/canonical_template_profile.v7.json').read_text())
    bindings={'bindings':[],'row_entities':{'ВЛ-0,4кВ':{'6':entity}}}
    review={'sheet':'ВЛ-0,4кВ','rows':[{'row':6,'entity_id':entity}],
        'plan_bound_materials':[{'entity_id':entity,'mark':'A1','quantity':2,'unit':'шт'}]}
    semantics={'schema_version':'1.0.0','source_document_sha256':'a'*64,'provider':'openrouter','model':'test',
        'questions':[],'items':[{'mark_raw':'A1','description_raw':'Поддерживающий зажим',
            'unit_raw':'шт','quantity_raw':'999','parent_entity_id':None,'scope':'aggregate',
            'category':'supporting','evidence_refs':['p1:native_text:0']}]}
    return doc,facts,bindings,review,profile,semantics


def test_material_binding_uses_plan_quantity_and_correct_semantic_columns():
    from ai36_pdf.material_bindings import plan_material_bindings
    args=fixture()
    before=copy.deepcopy(args)
    facts,bindings,review=plan_material_bindings(*args)
    assert args==before
    mapped=map_structured_facts(facts,args[4],bindings=bindings['bindings'],row_entities=bindings['row_entities'])
    writes={w['cell']:w['value'] for w in mapped['writes']}
    assert writes=={'AH6':'A1','AI6':2}
    assert review['material_resolution'][0]['quantity']==2


def test_complete_accepts_local_semantics_and_keeps_havan_customer_gate(tmp_path):
    import contextlib
    import io
    import pytest
    from ai36_pdf.cli import main
    root=Path(__file__).resolve().parents[1]
    source=root/'artifacts/aisks/havan/pipeline.v1/prepared_document.json'
    if not source.exists():
        pytest.skip('local Havan fixture unavailable')
    semantic={'schema_version':'1.0.0','source_document_sha256':'161c0310679bc018945aa070d5f794c8161ffca4011c341acea76dadcc808594',
        'provider':'openrouter','model':'test','questions':[],'items':[{
            'mark_raw':'ES 1500','description_raw':'Комплект промежуточной подвески',
            'unit_raw':None,'quantity_raw':None,'scope':'type_reference','parent_entity_id':None,
            'category':'supporting','evidence_refs':['p24:ocr:23']}]}
    sidecar=tmp_path/'semantics.json'; sidecar.write_text(json.dumps(semantic),encoding='utf-8')
    output=tmp_path/'filled.xlsx'
    with contextlib.redirect_stdout(io.StringIO()):
        result=main(['complete',str(source),'--metadata',str(root/'artifacts/aisks/havan/project_metadata.json'),
            '--profile',str(root/'artifacts/templates/canonical_template_profile.v7.json'),
            '--template',str(root/'artifacts/templates/canonical_blank.v7.xlsx'),'--sheet','ВЛ-0,4кВ',
            '--engineering-semantics',str(sidecar),'--output',str(output)])
    assert result==0
    review=json.loads(output.with_suffix('.review.json').read_text())
    # New explicit user approval releases only the proven ES1500 pair.
    assert any(r['mark']=='ES1500' and r['status']=='mapped' for r in review['material_resolution'])
    trace=json.loads(output.with_suffix('.mapping_trace.json').read_text())
    material = {e['cell']:e['value'] for e in trace['entries'] if e['field_key'].startswith('material.')}
    assert material == {'AH6':'ES1500', 'AI6':1}
    assert next(r for r in review['cell_coverage'] if r['cell']=='AH6')['status']=='written'


def test_existing_plan_mark_can_be_read_literally_inside_quoted_description():
    from ai36_pdf.material_bindings import plan_material_bindings
    args=list(fixture())
    args[-1]['items'][0].update(mark_raw=None,description_raw='Поддерживающий зажим A1')
    facts,bindings,review=plan_material_bindings(*args)
    mapped=map_structured_facts(facts,args[4],bindings=bindings['bindings'],row_entities=bindings['row_entities'])
    assert {w['cell']:w['value'] for w in mapped['writes']}=={'AH6':'A1','AI6':2}
    assert args[-1]['items'][0]['mark_raw'] is None


def test_material_mark_and_quantity_are_an_atomic_pair():
    from ai36_pdf.material_bindings import plan_material_bindings
    args=fixture()
    facts,bindings,_=plan_material_bindings(*args)
    bindings['bindings'][0]['cell']='AJ6'
    mapped=map_structured_facts(facts,args[4],bindings=bindings['bindings'],row_entities=bindings['row_entities'])
    assert not mapped['writes']
    assert any(i['code']=='INCOMPLETE_MATERIAL_SLOT' for i in mapped['review_issues'])


def test_two_connection_marks_use_two_slots_without_extra_support_rows():
    from ai36_pdf.material_bindings import plan_material_bindings
    args=list(fixture())
    args[0]['pages'][0]['native_text']['blocks'][0]['text']='Соединительный зажим A1; Соединительный зажим B2; 2 шт 3 шт 999 шт'
    value=json.dumps({'parent_entity_id':'support:plan:1','items':[
        {'mark_raw':'A1','quantity':2,'unit':'шт'},{'mark_raw':'B2','quantity':3,'unit':'шт'}]})
    args[1]['facts'][0]['normalized_value']=value
    args[3]['plan_bound_materials'].append({'entity_id':'support:plan:1','mark':'B2','quantity':3,'unit':'шт'})
    args[-1]['items'][0].update(description_raw='Соединительный зажим',category='connection')
    item=copy.deepcopy(args[-1]['items'][0]); item.update(mark_raw='B2',quantity_raw='3')
    args[-1]['items'].append(item)
    facts,bindings,_=plan_material_bindings(*args)
    mapped=map_structured_facts(facts,args[4],bindings=bindings['bindings'],row_entities=bindings['row_entities'])
    assert {w['cell']:w['value'] for w in mapped['writes']}=={'AL6':'A1','AM6':2,'AN6':'B2','AO6':3}
    assert bindings['row_entities']==args[2]['row_entities']


def test_unsupported_category_and_missing_parent_never_allocate_aggregate_totals():
    from ai36_pdf.material_bindings import plan_material_bindings
    args=list(fixture())
    args[3]['plan_bound_materials']=[]
    _,bindings,review=plan_material_bindings(*args)
    assert not bindings['bindings']
    assert any(r['status']=='parent_unresolved' for r in review['material_resolution'])


def test_category_is_not_borrowed_from_neighbour_in_same_block():
    from ai36_pdf.material_bindings import plan_material_bindings
    args=list(fixture())
    args[0]['pages'][0]['native_text']['blocks'][0]['text']='Анкерный зажим A1. Поддерживающий зажим B2. 999 шт.'
    facts,bindings,review=plan_material_bindings(*args)
    mapped=map_structured_facts(facts,args[4],bindings=bindings['bindings'],row_entities=bindings['row_entities'])
    assert not mapped['writes']
    assert any(r['status']=='association_unresolved' for r in review['material_resolution'])


def test_category_is_not_borrowed_from_another_cited_block():
    from ai36_pdf.material_bindings import plan_material_bindings
    args=list(fixture())
    args[0]['pages'][0]['native_text']['blocks']=[{'text':'Анкерный зажим A1 999 шт.'},
        {'text':'Поддерживающий зажим B2'}]
    args[-1]['items'][0]['evidence_refs'].append('p1:native_text:1')
    facts,bindings,review=plan_material_bindings(*args)
    mapped=map_structured_facts(facts,args[4],bindings=bindings['bindings'],row_entities=bindings['row_entities'])
    assert not mapped['writes']
    assert any(r['status']=='association_unresolved' for r in review['material_resolution'])


def test_separate_columns_need_one_explicit_logical_row():
    from ai36_pdf.material_bindings import plan_material_bindings
    args=list(fixture())
    args[0]['pages'][0].pop('native_text')
    args[0]['pages'][0]['ocr']={'status':'success','engine':'test','blocks':[
        {'text':'A1','bbox_px':[0,0,20,10]},
        {'text':'Поддерживающий зажим','bbox_px':[40,0,150,10]},
        {'text':'999 шт','bbox_px':[170,0,220,10]}]}
    args[-1]['items'][0]['evidence_refs']=['p1:ocr:0','p1:ocr:1','p1:ocr:2']
    args[3]['logical_engineering_rows']=[{'page':1,'block_indices':[0,1,2],
        'mark_raw':'A1','description_raw':'Поддерживающий зажим','status':'readable'}]
    facts,bindings,_=plan_material_bindings(*args)
    mapped=map_structured_facts(facts,args[4],bindings=bindings['bindings'],row_entities=bindings['row_entities'])
    assert {w['cell']:w['value'] for w in mapped['writes']}=={'AH6':'A1','AI6':2}


def test_logical_row_with_a_different_mark_in_description_is_not_proof():
    from ai36_pdf.material_bindings import plan_material_bindings
    args=list(fixture())
    args[0]['pages'][0].pop('native_text')
    args[0]['pages'][0]['ocr']={'status':'success','engine':'test','blocks':[
        {'text':'A1','bbox_px':[0,0,20,10]},
        {'text':'Поддерживающий зажим B2','bbox_px':[40,0,150,10]},
        {'text':'999 шт','bbox_px':[170,0,220,10]}]}
    args[-1]['items'][0]['evidence_refs']=['p1:ocr:0','p1:ocr:1','p1:ocr:2']
    args[3]['logical_engineering_rows']=[{'page':1,'block_indices':[0,1,2],
        'mark_raw':'A1','description_raw':'Поддерживающий зажим B2','status':'readable'}]
    facts,bindings,review=plan_material_bindings(*args)
    mapped=map_structured_facts(facts,args[4],bindings=bindings['bindings'],row_entities=bindings['row_entities'])
    assert not mapped['writes']
    assert any(r['status']=='association_unresolved' for r in review['material_resolution'])


@pytest.mark.parametrize('mark', ['BA1', 'A10'])
def test_foreign_mark_substring_is_rejected_through_parser_and_mapper(mark):
    from ai36_pdf.logical_engineering_rows import reconstruct_engineering_rows
    from ai36_pdf.material_bindings import plan_material_bindings
    args=list(fixture())
    value=json.loads(args[1]['facts'][0]['normalized_value'])
    value['items'][0]['mark_raw']=mark
    args[1]['facts'][0]['normalized_value']=json.dumps(value)
    args[1]['facts'][0]['raw_value']=json.dumps(value)
    args[3]['plan_bound_materials'][0]['mark']=mark
    def block(text,x,y,width=50):
        return {'text':text,'bbox_px':[x,y,x+width,y+10]}
    blocks=[block('Спецификация',100,0),block('Поз',0,30),
        block('Обозначение',40,30,80),block('Наименование',150,30,100),
        block('Ед.',300,30),block('Кол.',370,30),block('1',10,70,5),
        block(mark,40,70),block('Поддерживающий зажим A1',150,70,140),
        block('шт',310,70,15),block('999',390,70,20)]
    args[0]['pages'][0].pop('native_text')
    args[0]['pages'][0]['ocr']={'status':'success','engine':'test','blocks':blocks}
    rows=reconstruct_engineering_rows(args[0])['rows']
    assert len(rows)==1 and rows[0]['mark_raw']==mark and rows[0]['status']=='readable'
    args[3]['logical_engineering_rows']=rows
    args[-1]['items'][0].update(mark_raw=mark,evidence_refs=[f'p1:ocr:{i}' for i in (7,8,9,10)])
    facts,bindings,review=plan_material_bindings(*args)
    mapped=map_structured_facts(facts,args[4],bindings=bindings['bindings'],row_entities=bindings['row_entities'])
    assert not mapped['writes']
    assert any(r['status']=='association_unresolved' for r in review['material_resolution'])


def test_category_cannot_be_guessed_from_a_mark():
    from ai36_pdf.material_bindings import plan_material_bindings
    args=list(fixture())
    args[-1]['items'][0]['description_raw']='A1'
    _,bindings,review=plan_material_bindings(*args)
    assert not bindings['bindings']
    assert any(r['status']=='category_unresolved' for r in review['material_resolution'])


def test_unknown_engineering_provider_is_rejected():
    from ai36_pdf.material_bindings import plan_material_bindings
    args = fixture()
    args[-1]['provider'] = 'unapproved-provider'
    with pytest.raises(ValueError, match='Invalid engineering artifact envelope'):
        plan_material_bindings(*args)
