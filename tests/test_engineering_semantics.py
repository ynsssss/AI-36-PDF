import copy
import importlib
import json
from pathlib import Path
import pytest


def module():
    return importlib.import_module('ai36_pdf.engineering_semantics')


@pytest.mark.parametrize('change', [
    {'evidence_refs':['p2:ocr:0']}, {'description_raw':'invented'},
    {'parent_entity_id':'support:unknown','scope':'support'},
    {'parent_entity_id':'support:plan:1'}, {'quantity_raw':'1.5'},
    {'quantity_raw':'1'}, {'quantity_raw':'1,5 шт'}, {'category':'catalogue'},
    {'quantity_raw':1}, {'extra':True},
])
def test_reject_invalid_proposals(change):
    m = module()
    evidence = [{'evidence_id':'p1:ocr:0','page':1,'text':'Поддерживающая арматура ES1500 шт 1,5'}]
    context = {'known_entities':[{'entity_id':'support:plan:1','kind':'support','label':'№1'}]}
    item = dict(mark_raw='ES1500', description_raw='Поддерживающая арматура', unit_raw='шт', quantity_raw='1,5', parent_entity_id=None, scope='aggregate', category='supporting', evidence_refs=['p1:ocr:0'])
    item.update(change)
    with pytest.raises(ValueError):
        m.validate_engineering_result({'items':[item], 'questions':[]}, evidence, context)


def test_bounded_coverage_resume_and_context(tmp_path):
    m = module()
    extracted = {'document':{'sha256':'a'*64},'pages':[
        {'page':i, 'ocr':{'status':'success','blocks':[{'text':'item '+str(i)+' x'*50}]}}
        for i in range(1,5)]}
    context = {'known_entities':[{'entity_id':'support:plan:1','kind':'support','label':'№1'}],
               'logical_rows':[{'page':i,'raw_text':'row '+str(i)} for i in range(1,5)],
               'plan_bound_materials':[{'entity_id':'support:plan:1','evidence':[{'page':1,'raw_item':'x'},{'page':4,'raw_item':'y'}]}]}
    before = copy.deepcopy((extracted,context))
    class Client:
        base_url = 'offline://test'
        last_response_metadata = {'request_id':'offline'}
        def __init__(self): self.calls = []
        def complete_json(self, messages):
            self.calls.append(messages)
            return {'items':[], 'questions':[{'question':'review','evidence_refs':[]}]}
    client = Client()
    single = [{'evidence_id':'p1:ocr:0','page':1,'source':'ocr','block_index':0,'text':'item 1'+' x'*50}]
    # A small ceiling forces page-sized requests without truncation.
    limit = 4300
    result = m.run_engineering_semantics(extracted,client,model='offline',context=context,checkpoint_dir=tmp_path,max_request_bytes=limit)
    assert result['schema_version'] == '1.0.0'
    assert result['questions'] == [{'question':'review','evidence_refs':[]}]
    seen = []
    for messages in client.calls:
        assert len(json.dumps({'model':'offline','messages':messages,'response_format':{'type':'json_object'},'stream':False},ensure_ascii=False).encode()) <= limit
        payload = json.loads(messages[1]['content'])
        seen.extend(r['evidence_id'] for r in payload['evidence'])
        pages = {r['page'] for r in payload['evidence']}
        assert all(r['page'] in pages for r in payload['context']['logical_rows'])
        assert all(e['page'] in pages for r in payload['context']['plan_bound_materials'] for e in r['evidence'])
        assert payload['context']['known_entities'] == context['known_entities']
    assert sorted(seen) == [f'p{i}:ocr:0' for i in range(1,5)]
    n = len(client.calls)
    assert m.run_engineering_semantics(extracted,client,model='offline',context=context,checkpoint_dir=tmp_path,max_request_bytes=limit) == result
    assert len(client.calls) == n
    context2 = copy.deepcopy(context)
    context2['known_entities'][0]['label'] = 'changed'
    m.run_engineering_semantics(extracted,client,model='offline',context=context2,
                                checkpoint_dir=tmp_path/'changed-context',max_request_bytes=limit)
    assert len(client.calls) > n
    checkpoint = next(tmp_path.glob('*.json'))
    data = json.loads(checkpoint.read_text())
    assert data['provider_response'] == client.last_response_metadata
    data['response']['questions'] = []
    checkpoint.write_text(json.dumps(data))
    with pytest.raises(ValueError, match='Engineering semantics failed'):
        m.run_engineering_semantics(extracted,client,model='offline',context=context,checkpoint_dir=tmp_path,max_request_bytes=limit)
    assert (extracted,context) == before


def test_invalid_enum_types_are_validation_errors():
    m = module()
    item = dict(mark_raw=None, description_raw='x',unit_raw=None,quantity_raw=None,
                parent_entity_id=None,scope=[],category=None,evidence_refs=['p1:ocr:0'])
    with pytest.raises(ValueError):
        m.validate_engineering_result({'items':[item],'questions':[]},
            [{'evidence_id':'p1:ocr:0','page':1,'text':'x'}], {'known_entities':[]})


def test_offline_oversize_and_redacted_no_retry(tmp_path):
    m = module()
    extracted = {'document':{'sha256':'a'*64},'pages':[{'page':1,'ocr':{'status':'success','blocks':[{'text':'x'}]}}]}
    context = {'known_entities':[], 'logical_rows':[], 'plan_bound_materials':[]}
    class Client:
        calls = 0
        def complete_json(self,messages):
            self.calls += 1
            raise RuntimeError('secret-source-and-token')
    client = Client()
    with pytest.raises(ValueError,match='Engineering semantics failed') as error:
        m.run_engineering_semantics(extracted,client,model='offline',context=context,checkpoint_dir=tmp_path,max_request_bytes=1)
    assert client.calls == 0
    with pytest.raises(ValueError,match='Engineering semantics failed') as error:
        m.run_engineering_semantics(extracted,client,model='offline',context=context,checkpoint_dir=tmp_path)
    assert 'secret' not in str(error.value)
    assert client.calls == 1
    assert not list(tmp_path.glob('*.json'))


def test_runner_retains_bad_proposals_but_never_promotes_unquoted_units(tmp_path):
    m=module()
    extracted={'document':{'sha256':'a'*64},'pages':[{'page':1,'ocr':{
        'status':'success','blocks':[{'text':'Зажим A1 2'}]}}]}
    context={'known_entities':[],'logical_rows':[],'plan_bound_materials':[]}
    class Client:
        calls=0
        def complete_json(self,messages):
            self.calls+=1
            good=dict(mark_raw='A1',description_raw='Зажим',unit_raw=None,quantity_raw='2',
                parent_entity_id=None,scope='aggregate',category=None,evidence_refs=['p1:ocr:0'])
            bad={**good,'unit_raw':'шт'}
            return {'items':[good,bad],'questions':[]}
    client=Client()
    result=m.run_engineering_semantics(extracted,client,model='test',context=context,checkpoint_dir=tmp_path)
    assert len(result['items'])==1
    assert len(result['rejected_items'])==1
    assert result['rejected_items'][0]['proposal']['unit_raw']=='шт'
    assert result['questions']
    assert m.run_engineering_semantics(extracted,client,model='test',context=context,checkpoint_dir=tmp_path)==result
    assert client.calls==1


def test_prompt_matches_single_block_quote_validator():
    m=module()
    assert 'single cited evidence block' in m.engineering_messages([],{'known_entities':[]})[0]['content']


def test_semantic_prompt_and_valid_quotes():
    m = module()
    evidence = [{'evidence_id':'p1:ocr:0','page':1,'text':'Поддерживающая арматура ES1500 шт 1,5'}]
    context = {'known_entities':[{'entity_id':'support:plan:1','kind':'support','label':'№1'}], 'logical_rows':[], 'plan_bound_materials':[]}
    item = dict(mark_raw='ES1500', description_raw='Поддерживающая арматура', unit_raw='шт', quantity_raw='1,5', parent_entity_id=None, scope='aggregate', category='supporting', evidence_refs=['p1:ocr:0'])
    response = {'items':[item], 'questions':[]}
    before = copy.deepcopy((evidence, context, response))
    assert m.validate_engineering_result(response, evidence, context) == response
    prompt = m.engineering_messages(evidence, context)[0]['content']
    for word in ['поддерживающая', 'натяжная', 'сцепная', 'соединительная', 'контактная', 'оттяжки', 'траверсы', 'логист', 'эксплуатацион', 'агрегат']:
        assert word in prompt.lower()
    assert (evidence, context, response) == before
