import copy
import json
from pathlib import Path
import pytest
from ai36_pdf.discovery import VERSION, records_for_discovery
from ai36_pdf.llm_batch import _digest
from ai36_pdf.completion import prepare_completion
from ai36_pdf.metadata import load_project_metadata
from ai36_pdf.mapping import map_structured_facts
from fixture_gate import require

ROOT=Path(__file__).resolve().parents[1]


def inputs():
    root=require('artifacts/aisks/ilyin_pd7117118.v1')
    doc=json.loads((root/'full_ocr/extracted_document.json').read_text())
    metadata=load_project_metadata(root/'project_metadata.json',expected_document_sha256=doc['document']['sha256'])
    profile=json.loads((ROOT/'artifacts/templates/canonical_template_profile.v7.json').read_text())
    ref=next(r['evidence_id'] for r in records_for_discovery(doc) if r['source']=='native_text')
    record=next(r for r in records_for_discovery(doc) if r['evidence_id']==ref)
    # The fixture establishes a text-backed primary line, not invented engineering values.
    raw=record['text'].split()[0]
    artifact={'schema_version':'1.0.0','endpoint':None,'rejected_items':[],
              'request_hashes':['b'*64],
              'covered_evidence_ids':[r['evidence_id'] for r in records_for_discovery(doc)],
              'source_document_sha256':doc['document']['sha256'],'extracted_sha256':_digest(doc),
              'prompt_version':VERSION,'provider':'offline-test','model':'offline-test',
              'items':[{'entity_type':'line','entity_label':None,'existing':'unknown',
                        'field_key':'line.name','raw_value':raw,'unit':None,'evidence_refs':[ref]}],
              'questions':[]}
    return doc,metadata,profile,artifact


def test_generic_requires_discovery_and_stays_on_normal_mapper():
    doc,metadata,profile,artifact=inputs()
    with pytest.raises(ValueError,match='requires validated LLM'):
        prepare_completion(doc,metadata,profile,sheet='ВЛ-0,4кВ')
    facts,bindings,review=prepare_completion(doc,metadata,profile,sheet='ВЛ-0,4кВ',discovery=artifact)
    mapped=map_structured_facts(facts,profile,bindings=bindings['bindings'],row_entities=bindings['row_entities'])
    assert mapped['writes']
    assert not any(f['field_key']=='support.object_count' for f in facts['facts'])
    assert len(review['rows'])==2


def test_local_correction_keeps_real_proposal_and_distinct_provenance():
    doc,metadata,profile,artifact=inputs()
    ref='p4:native_text:8'
    original={'entity_type':'line','entity_label':None,'existing':'unknown',
        'field_key':'length.route_km','raw_value':'0,105','unit':'км',
        'evidence_refs':['p4:native_text:7']}
    artifact['rejected_items']=[{'item':original,'reason':'original wrong citation'}]
    corrected=dict(original,evidence_refs=[ref])
    artifact['local_review']={'reviewer':'offline source audit','corrections':[
        {'original_item_sha256':_digest(original),'item':corrected,'reason':'Correct adjacent citation'}],
        'selections':[],'questions':[],'question_decisions':[]}
    facts,bindings,review=prepare_completion(doc,metadata,profile,sheet='ВЛ-0,4кВ',discovery=artifact)
    mapped=map_structured_facts(facts,profile,bindings=bindings['bindings'],row_entities=bindings['row_entities'])
    length=next(f for f in facts['facts'] if f['field_key']=='length.route_km')
    assert length['status']=='present' and length['normalized_value']=='0.105'
    assert any(e['field_key']=='length.route_km' for e in mapped['mapping_trace'])
    config=length['provenance'][0]['config']
    assert config['origin']=='local_review_of_llm_proposal'
    assert config['original_item_sha256']==_digest(original)
    assert artifact['rejected_items'][0]['item']==original
    assert corrected not in artifact['items']
    # A reviewer may repair citations/neutralize status, never invent a value or role.
    for key,value in [('raw_value','0,106'),('field_key','length.wire_km'),
                      ('entity_label','№3'),('original_item_sha256','0'*64)]:
        altered=copy.deepcopy(artifact)
        correction=altered['local_review']['corrections'][0]
        (correction if key=='original_item_sha256' else correction['item'])[key]=value
        with pytest.raises(ValueError):
            prepare_completion(doc,metadata,profile,sheet='ВЛ-0,4кВ',discovery=altered)


def test_local_scope_selection_is_explicit_and_preserves_alternatives():
    doc,metadata,profile,artifact=inputs()
    source=next(r for r in records_for_discovery(doc) if r['evidence_id']=='p4:native_text:8')
    native=next(p for p in doc['pages'] if p['page']==4)['native_text']['blocks']
    heading_ref=f'p4:native_text:{len(native)}'
    native.append({'text':'Строительные работы ВЛ-0,4кВ','bbox_pt':[10,10,300,40]})
    for raw,ref in [(source['text'],source['evidence_id']),('Строительные работы ВЛ-0,4кВ',heading_ref)]:
        artifact['items'].append({'entity_type':'project','entity_label':None,'existing':'unknown',
            'field_key':'project.technical_solutions','raw_value':raw,'unit':None,'evidence_refs':[ref]})
    artifact['extracted_sha256']=_digest(doc)
    artifact['covered_evidence_ids']=[r['evidence_id'] for r in records_for_discovery(doc)]
    facts,_,_=prepare_completion(doc,metadata,profile,sheet='ВЛ-0,4кВ',discovery=artifact)
    assert next(f for f in facts['facts'] if f['field_key']=='project.technical_solutions')['status']=='conflict'
    artifact['local_review']={'reviewer':'offline source audit','corrections':[],
        'selections':[{'field_key':'project.technical_solutions','raw_value':source['text'],
                       'evidence_refs':[source['evidence_id']],
                       'reason':'Assignment scope, not the general construction heading'}],
        'questions':[],'question_decisions':[]}
    facts,_,_=prepare_completion(doc,metadata,profile,sheet='ВЛ-0,4кВ',discovery=artifact)
    scope=next(f for f in facts['facts'] if f['field_key']=='project.technical_solutions')
    assert scope['status']=='present' and len(scope['candidates'])==2
    assert scope['raw_value']==source['text']
    assert scope['provenance'][0]['config']['local_selection_reason']
    artifact['local_review']['selections'][0]['raw_value']='invented scope'
    with pytest.raises(ValueError,match='selection'):
        prepare_completion(doc,metadata,profile,sheet='ВЛ-0,4кВ',discovery=artifact)


def test_local_questions_archive_stale_claims_and_bind_real_targets():
    doc,metadata,profile,artifact=inputs()
    ref=artifact['items'][0]['evidence_refs'][0]
    original={'question':'Питающая цепочка якобы отсутствует','evidence_refs':[ref]}
    artifact['questions']=[original]
    artifact['local_review']={'reviewer':'offline source audit','corrections':[],'selections':[],
        'questions':[{'question':'Уточнить официальное имя линии','field_keys':['line.name'],
                      'entity_label':None,'evidence_refs':[ref]}],
        'question_decisions':[{'question_sha256':_digest(original),'disposition':'replaced',
                               'reason':'Narrowed to the unresolved engineering issue'}]}
    _,_,review=prepare_completion(doc,metadata,profile,sheet='ВЛ-0,4кВ',discovery=artifact)
    assert len(review['questions'])==1
    assert review['questions'][0]['cells']=='O4'
    assert review['questions'][0]['question']=='Уточнить официальное имя линии'
    assert review['question_archive'][0]['question']==original['question']
    assert review['question_archive'][0]['disposition']=='replaced'
    for section,key,value in [('questions','field_keys',['invented.field']),
                              ('question_decisions','question_sha256','0'*64)]:
        changed=copy.deepcopy(artifact)
        changed['local_review'][section][0][key]=value
        with pytest.raises(ValueError):
            prepare_completion(doc,metadata,profile,sheet='ВЛ-0,4кВ',discovery=changed)
    artifact['local_review']['question_decisions']=[]
    with pytest.raises(ValueError):
        prepare_completion(doc,metadata,profile,sheet='ВЛ-0,4кВ',discovery=artifact)


def test_source_identity_tampering_is_rejected():
    doc,metadata,profile,artifact=inputs()
    artifact['extracted_sha256']='0'*64
    with pytest.raises(ValueError,match='different evidence'):
        prepare_completion(doc,metadata,profile,sheet='ВЛ-0,4кВ',discovery=artifact)


def test_supplemental_visual_question_has_page_provenance():
    doc,metadata,profile,artifact=inputs()
    record={'evidence_id':'p24:visual_review:test','page':24,'source':'visual_review','block_index':None,
            'text':'N°3','bbox_px':[1.0,2.0,30.0,40.0],'engine':'vision','config':{}}
    artifact['supplemental_evidence']=[record]
    artifact['covered_evidence_ids'].append(record['evidence_id'])
    artifact['items'].append({'entity_type':'support','entity_label':'N°3','existing':'unknown',
        'field_key':'support.drawing_label','raw_value':'N°3','unit':None,'evidence_refs':[record['evidence_id']]})
    artifact['questions']=[{'question':'Проверить метку','evidence_refs':[record['evidence_id']]}]
    artifact['extracted_sha256']=_digest(doc)
    facts,bindings,review=prepare_completion(doc,metadata,profile,sheet='ВЛ-0,4кВ',discovery=artifact)
    assert review['questions'][0]['sources']==[24]
    fact=next(f for f in facts['facts'] if f['field_key']=='support.drawing_label')
    assert fact['status']=='unresolved'
    assert fact['candidates'][0]['raw_value']=='N°3'
    assert fact['provenance'][0]['page']==24
    assert not any(row.get('entity_id','').startswith('support:') for row in review['rows'])


@pytest.mark.parametrize('field,raw,label,unit,source',[
    ('support.pole_count','1.5','№1','шт','Опора №1: 1.5 шт стоек'),
    ('support.pole_mark','СВ110','N°1',None,'Опора N°1 — СВ95; опора N°2 — СВ110'),
    ('conductor.mark','СИП-4',None,None,'Провод СИП-4 4х16'),
])
def test_unsafe_discovery_is_rejected_before_planner_or_mapper(field,raw,label,unit,source):
    doc,metadata,profile,artifact=inputs()
    native=next(p for p in doc['pages'] if p['native_text']['status']=='usable')
    index=len(native['native_text']['blocks'])
    native['native_text']['blocks'].append({'text':source,'bbox_pt':[10,10,300,40]})
    artifact['items'].append({'entity_type':'support' if label else 'line',
        'entity_label':label,'existing':'unknown','field_key':field,'raw_value':raw,
        'unit':unit,'evidence_refs':[f'p{native["page"]}:native_text:{index}']})
    artifact['extracted_sha256']=_digest(doc)
    artifact['covered_evidence_ids']=[r['evidence_id'] for r in records_for_discovery(doc)]
    with pytest.raises(ValueError,match='invalid accepted proposals'):
        prepare_completion(doc,metadata,profile,sheet='ВЛ-0,4кВ',discovery=artifact)


@pytest.mark.parametrize('linked', [True, False], ids=['apposed-circuit', 'unattached-mentions'])
def test_support_rows_are_dynamic_not_havan_fixed_positions(linked):
    doc,metadata,profile,artifact=inputs()
    native=next(p for p in doc['pages'] if p['native_text']['status']=='usable')
    _support_row_fixture(doc, artifact, native, linked, [('27','new','ЧА23'),('12','new','П11')])
    facts,bindings,review=prepare_completion(doc,metadata,profile,sheet='ВЛ-0,4кВ',discovery=artifact)
    supports=[r for r in review['rows'] if r['entity_id'].startswith('support:')]
    assert [r['row'] for r in supports]==([5,6] if linked else [])
    assert [r['entity_id'].rsplit(':',1)[1] for r in supports]==(['12','27'] if linked else [])
    assert {f['normalized_value'] for f in facts['facts']
            if f['field_key']=='support.drawing_label' and f['status']=='present'}=={'№12','№27'}
    assert not any(f['field_key']=='support.object_count' for f in facts['facts'])


@pytest.mark.parametrize('linked', [True, False], ids=['apposed-circuit', 'unattached-mentions'])
def test_existing_support_precedes_new_support_even_with_higher_number(linked):
    doc,metadata,profile,artifact=inputs()
    native=next(p for p in doc['pages'] if p['native_text']['status']=='usable')
    _support_row_fixture(doc, artifact, native, linked, [('1','new','УА23'),('44','existing','')])
    _,_,review=prepare_completion(doc,metadata,profile,sheet='ВЛ-0,4кВ',discovery=artifact)
    supports=[r for r in review['rows'] if r['entity_id'].startswith('support:')]
    assert [r['entity_id'].rsplit(':',1)[1] for r in supports]==(['44','1'] if linked else [])
    assert [r['row'] for r in supports]==([5,6] if linked else [])


def _support_row_fixture(doc, artifact, native, linked, supports):
    blocks=native['native_text']['blocks']
    circuit='ВЛ 0,4 кВ Л.1 СТП - 80188'
    artifact['items'][0].update(raw_value=circuit, evidence_refs=['p4:native_text:4'])
    for offset,(number,role,mark) in enumerate(supports):
        label='№'+number
        prefix={'new':'Проектируемая опора', 'existing':'Существующая опора'}[role]
        ref=f'p{native["page"]}:native_text:{len(blocks)}'
        clause=f'{prefix} {label}' + (f' {circuit}' if linked else '')
        blocks.append({'text':f'{clause} {mark}'.rstrip(), 'bbox_pt':[10,10+40*offset,300,30+40*offset]})
        artifact['items'].append({'entity_type':'support','entity_label':label,'existing':role,
            'field_key':'support.drawing_label','raw_value':label,'unit':None,
            'evidence_refs':[ref]})
    artifact['extracted_sha256']=_digest(doc)
    artifact['covered_evidence_ids']=[r['evidence_id'] for r in records_for_discovery(doc)]
