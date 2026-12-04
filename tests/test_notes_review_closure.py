"""Regression closure for independently reported Stage G omissions."""
import json
from pathlib import Path

from ai36_pdf.notes import collect_notes
from fixture_gate import require

SHA='a'*64
ROOT=Path(__file__).resolve().parents[1]


def test_native_fallback_matches_ocr_and_preserves_original_text():
    extracted={'document':{'sha256':SHA},'pages':[{'page':1,
        'ocr':{'blocks':[{'text':'OCR ORIGINAL'}]},
        'native_text':{'blocks':[{'text':'NATIVE ORIGINAL'}]}}]}
    review={'engineering_issues':[
        {'page':1,'block_indices':[0],'code':'unparsed'},
        {'page':1,'native_block_indices':[0],'code':'unparsed'}]}
    notes=collect_notes(extracted,{'document':{'sha256':SHA}},review,{})
    assert len(notes)==2
    assert any('NATIVE ORIGINAL' in n['raw_text'] for n in notes)
    assert any('OCR ORIGINAL' in n['raw_text'] for n in notes)
    assert all('недоступен' not in n['raw_text'] for n in notes)


def test_all_merged_source_ids_reach_literal_text_trace_and_coverage(tmp_path):
    from test_notes_mapping import setup_profile,mapped
    records=[{'page':1,'block_indices':[0],'raw_text':'Один исходник',
        'code':'unparsed','source_id':sid} for sid in ['SOURCE-A','SOURCE-B']]
    notes=collect_notes({'document':{'sha256':SHA}}, {'document':{'sha256':SHA}},
                         {'engineering_issues':records},{})
    assert len(notes)==1 and set(notes[0]['source_ids'])=={'SOURCE-A','SOURCE-B'}
    assert all(s in notes[0]['text'] for s in ['SOURCE-A','SOURCE-B'])
    _,_,profile=setup_profile(tmp_path)
    result=mapped(profile,notes)
    assert set(result['mapping_trace'][0]['source_ids'])=={'SOURCE-A','SOURCE-B'}
    assert set(result['notes_coverage'][0]['source_ids'])=={'SOURCE-A','SOURCE-B'}
    assert all(s in result['writes'][0]['value'] for s in ['SOURCE-A','SOURCE-B'])


def discovery_fixture():
    extracted={'document':{'sha256':SHA},'pages':[{'page':1,'render':{'dpi':150},
        'native_text':{'status':'usable','text':'ORIGINAL №3','blocks':[{'text':'ORIGINAL №3','bbox_pt':[1,1,30,10]}]},
        'ocr':{'status':'not_required','blocks':[]}}]}
    artifact={'source_document_sha256':SHA,'rejected_items':[], 'supplemental_evidence':[],
              'local_review':{'questions':[],'corrections':[],'selections':[],'question_decisions':[]}}
    return extracted,artifact


def test_rejected_malformed_and_unknown_reference_remain_explicitly_quarantined():
    extracted,artifact=discovery_fixture()
    item={'invalid_key':'not_a_supported_field','raw_value':'BAD PROPOSAL','evidence_refs':['p999:ocr:77']}
    artifact['rejected_items']=[{'item':item,'reason':'invalid_item_shape'}]*2
    notes=collect_notes(extracted,{'document':{'sha256':SHA}},{'discovery':artifact},{})
    assert len(notes)==1 and 'BAD PROPOSAL' in notes[0]['text']
    assert 'Непроверенные ссылки' in notes[0]['text']
    assert notes[0]['source_position']['page'] is None and notes[0]['parent_entity_id'] is None
    assert all(ref['page']!=999 for ref in notes[0]['evidence_refs'])


def test_discovery_foreign_document_or_extraction_is_rejected():
    import pytest
    extracted,artifact=discovery_fixture()
    artifact['source_document_sha256']='b'*64
    with pytest.raises(ValueError,match='document'):
        collect_notes(extracted,{'document':{'sha256':SHA}},{'discovery':artifact},{})
    artifact['source_document_sha256']=SHA; artifact['extracted_sha256']='0'*64
    with pytest.raises(ValueError,match='extracted'):
        collect_notes(extracted,{'document':{'sha256':SHA}},{'discovery':artifact},{})


def test_foreign_supplement_never_becomes_current_source_and_history_not_reopened():
    extracted,artifact=discovery_fixture()
    artifact['supplemental_evidence']=[{'evidence_id':'p1:visual_review:foreign','page':1,
        'source':'visual_review','text':'FOREIGN READING','config':{'source_document_sha256':'b'*64}}]
    artifact['rejected_items']=[{'item':{'raw_value':'OWN REJECTED','evidence_refs':['p1:visual_review:foreign']},'reason':'invalid_reading'}]
    artifact['local_review']['questions']=[{'question':'ACTIVE QUESTION','evidence_refs':['p1:native_text:0']}]
    artifact['local_review']['question_decisions']=[{'reason':'HISTORICAL RESOLVED','disposition':'resolved'}]
    notes=collect_notes(extracted,{'document':{'sha256':SHA}},{'discovery':artifact},{})
    text='\n'.join(n['text'] for n in notes)
    assert 'ACTIVE QUESTION' in text and 'ORIGINAL №3' in text
    assert 'FOREIGN READING' not in text and 'HISTORICAL RESOLVED' not in text
    assert all(n['parent_entity_id'] is None for n in notes)


def test_real_rejected_ilyin_reading_and_quarantine_reason_are_notes_not_facts():
    require('artifacts/aisks/ilyin_pd7117118.v1/full_ocr/extracted_document.json')
    fixture=json.loads((ROOT/'tests/fixtures/stage_c/ilyin_rejected_reading.json').read_text())
    review=fixture['review']
    facts=fixture['facts']
    extracted=json.loads((ROOT/'artifacts/aisks/ilyin_pd7117118.v1/full_ocr/extracted_document.json').read_text())
    before=json.dumps(facts,sort_keys=True)
    notes=collect_notes(extracted,facts,review,{})
    rejected=review['discovery']['rejected_items'][0]
    selected=[n for n in notes if n['reason']=='discovery_rejected' and 'p25:ocr:77' in n['text']]
    assert selected
    assert any(rejected['reason'] in n['text'] and '№5' in n['text'] and '№3' in n['text'] for n in selected)
    assert all(n['parent_entity_id'] is None for n in selected)
    assert all('Отклонённое предложение' in n['text'] for n in selected)
    assert json.dumps(facts,sort_keys=True)==before
