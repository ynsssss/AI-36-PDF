"""Offline safety/real-PDF tracer for the experimental source-only pilot."""
import importlib.util
from pathlib import Path
import sys
import pytest
import pymupdf


def load_pilot():
    path = Path(__file__).resolve().parents[1] / 'spikes/agentic_document_research_pilot.py'
    assert path.exists(), 'Source-only pilot tool executor has not been implemented'
    spec = importlib.util.spec_from_file_location('source_only_pilot', path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_pilot_reads_actual_pdf_and_refuses_paths_and_invalid_regions(tmp_path):
    module = load_pilot()
    source = tmp_path / 'source.pdf'
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((30, 40), 'SOURCE ONLY 71')
    doc.save(source)
    doc.close()
    tools = module.Reader({'target': source}, tmp_path / 'observations')
    observation = tools.execute({'tool': 'text', 'document': 'target', 'page': 1})
    assert 'SOURCE ONLY 71' in observation['text']
    assert observation['source']['page'] == 1
    assert observation['source']['document_sha256'] == module.digest(source)
    for action in [
        {'tool': 'shell', 'command': 'anything'},
        {'tool': 'text', 'document': '../source.pdf', 'page': 1},
        {'tool': 'text', 'document': 'target', 'page': 0},
        {'tool': 'text', 'document': 'target', 'page': True},
        {'tool': 'image', 'document': 'target', 'page': 1, 'region': [-1, 0, 1, 1]},
        {'tool': 'image', 'document': 'target', 'page': 1, 'region': [0, 0, 10, 10]},
        {'tool': 'text', 'document': 'target', 'page': 1, 'path': '/etc/passwd'},
    ]:
        with pytest.raises(ValueError):
            tools.execute(action)
    image = tools.execute({'tool': 'image', 'document': 'target', 'page': 1, 'region': [0, 0, 1, 0.5]})
    assert Path(image['image_path']).is_file()
    assert image['image_sha256'] == module.digest(Path(image['image_path']))
    assert image['source']['region_normalized'] == [0, 0, 1, 0.5]
    assert max(image['dimensions']) <= 2048


def test_pilot_map_search_contact_and_existing_ocr_adapter(tmp_path):
    module = load_pilot()
    source = tmp_path / 'source.pdf'
    doc = pymupdf.open()
    for text in ('FIRST SOURCE', 'SECOND SOURCE'):
        doc.new_page().insert_text((30, 40), text)
    doc.save(source)
    doc.close()
    calls = []
    class OCRFixture:
        def recognize(self, path, *, page, config):
            calls.append((Path(path), page, config))
            return [{'text': 'OCR observation', 'bbox_px': [0, 0, 10, 10], 'score': 0.9}]
    reader = module.Reader({'target': source}, tmp_path / 'observations', ocr=OCRFixture())
    mapping = reader.execute({'tool': 'map', 'document': 'target'})
    assert mapping['page_count'] == 2 and len(mapping['pages']) == 2
    search = reader.execute({'tool': 'search', 'document': 'target', 'query': 'SECOND'})
    assert search['hits'][0]['page'] == 2
    overview = reader.execute({'tool': 'overview', 'document': 'target', 'start': 1})
    assert overview['pages'] == [1, 2]
    reading = reader.execute({'tool': 'ocr', 'document': 'target', 'page': 2})
    assert reading['blocks'][0]['text'] == 'OCR observation'
    assert reading['coordinate_namespace'] == 'crop_local_pixels'
    assert calls[0][1] == 2
    assert reader.image_count == 1  # OCR image is local, not sent externally.


def test_pilot_loop_checkpoints_proposals_and_quarantines_invented_evidence(tmp_path):
    module = load_pilot()
    source = tmp_path / 'source.pdf'
    doc = pymupdf.open()
    doc.new_page().insert_text((30, 40), 'SOURCE ONLY 71')
    doc.save(source)
    doc.close()
    reader = module.Reader({'target': source}, tmp_path / 'observations')
    class FakeClient:
        last_response_metadata = {'request_id': 'offline-fixture', 'usage': {'prompt_tokens': 10, 'completion_tokens': 10}}
        def __init__(self): self.calls = 0
        def complete_json(self, messages):
            self.calls += 1
            if self.calls == 1:
                return {'status':'continue','actions':[{'tool':'text','document':'target','page':1}],
                        'registry':{'objects':[], 'facts':[], 'relations':[]},'questions':[]}
            return {'status':'done','actions':[], 'questions':[],
                    'registry':{'objects':[], 'relations':[], 'facts':[
                        {'id':'good','evidence_ids':['observation:1'], 'value':'71'},
                        {'id':'forged','evidence_ids':['invented'], 'value':'999'}]}}
    client = FakeClient()
    result = module.run_pilot(reader, client, {'template':'fixture'}, tmp_path/'run', max_calls=2)
    assert client.calls == 2
    assert result['stop_reason'] == 'completed_with_unaccepted_proposals'
    assert result['registry']['facts'][0]['id'] == 'good'
    assert result['rejected_proposals'][0]['id'] == 'forged'
    assert len(list((tmp_path/'run').glob('checkpoint_*.json'))) == 2
    assert result['admission_status'] == 'proposals_only_not_export_authority'


def test_pilot_call_limit_is_not_completion(tmp_path):
    module = load_pilot()
    doc = pymupdf.open()
    doc.new_page()
    source = tmp_path/'source.pdf'
    doc.save(source)
    doc.close()
    reader = module.Reader({'target':source},tmp_path/'observations')
    class FakeClient:
        last_response_metadata = {}
        def complete_json(self,messages):
            return {'status':'continue','actions':[], 'questions':['need more reading'],
                    'registry':{'objects':[], 'facts':[], 'relations':[]}}
    result = module.run_pilot(reader,FakeClient(),{},tmp_path/'run',max_calls=1)
    assert result['stop_reason']=='limit_calls'
    assert result['questions']==['need more reading']


def test_pilot_transport_keeps_images_and_rejects_truncated_generation():
    module = load_pilot()
    from ai36_pdf.openrouter import OpenRouterConfig
    import httpx
    import json
    calls=[]
    def respond(request):
        calls.append(json.loads(request.content))
        return httpx.Response(200,json={'id':'fixture','model':'configured','usage':{},
            'choices':[{'finish_reason':'length','message':{'content':'{}'}}]})
    config=OpenRouterConfig('synthetic-key','configured','https://example.invalid',10)
    transport=httpx.MockTransport(respond)
    client=module.PilotClient(config, transport=transport)
    messages=[{'role':'user','content':[{'type':'image_url','image_url':{'url':'data:image/png;base64,c3ludGhldGlj'}}]}]
    with pytest.raises(ValueError,match='truncated'):
        client.complete_json(messages)
    assert calls[0]['messages']==messages
    assert calls[0]['model']=='configured'
    assert calls[0]['reasoning']['effort']=='low'
    assert calls[0]['response_format']['type']=='json_schema'
    schema=calls[0]['response_format']['json_schema']['schema']
    from jsonschema import validate, ValidationError
    with pytest.raises(ValidationError):
        validate({'actions':[], 'registry':{'objects':[],'facts':[],'relations':[]},'questions':[]},schema)
    assert client.last_response_metadata['request_id']=='fixture'


def test_example_dates_are_serialized_explicitly_not_copied_as_target_facts():
    from datetime import datetime, date
    import importlib
    runner=importlib.import_module('scripts.run_research_pilot')
    assert runner.excel_value(datetime(2025, 1, 2, 0, 0))=='2025-01-02T00:00:00'
    assert runner.excel_value(date(2025, 1, 2))=='2025-01-02'
    assert runner.excel_value('Original source label')=='Original source label'
    assert runner.excel_value(2)==2


def test_failed_generation_usage_is_not_lost(tmp_path):
    module=load_pilot()
    doc=pymupdf.open()
    doc.new_page()
    source=tmp_path/'source.pdf'
    doc.save(source)
    doc.close()
    reader=module.Reader({'target':source},tmp_path/'observations')
    class FailedClient:
        last_response_metadata={}
        def complete_json(self,messages):
            self.last_response_metadata={'usage':{'prompt_tokens':71,'completion_tokens':42}}
            raise ValueError('truncated')
    result=module.run_pilot(reader,FailedClient(),{},tmp_path/'run',max_calls=1)
    assert result['stop_reason']=='technical_failure'
    assert result['prompt_tokens']==71 and result['completion_tokens']==42


def test_pilot_http_dependency_is_declared():
    import tomllib
    manifest=tomllib.loads((Path(__file__).resolve().parents[1]/'pyproject.toml').read_text())
    assert any(dependency.startswith('httpx') for dependency in manifest['project']['optional-dependencies']['llm'])


def test_missing_status_requests_one_repair_without_executing_unvalidated_actions(tmp_path):
    module=load_pilot()
    doc=pymupdf.open()
    doc.new_page()
    source=tmp_path/'source.pdf'
    doc.save(source)
    doc.close()
    reader=module.Reader({'target':source},tmp_path/'observations')
    class Client:
        last_response_metadata={}
        def __init__(self): self.calls=0
        def complete_json(self,messages):
            self.calls+=1
            if self.calls==1:
                return {'actions':[{'tool':'text','document':'target','page':1}],
                        'registry':{'objects':[],'facts':[],'relations':[]},'questions':[]}
            assert 'invalid_response_contract' in str(messages)
            return {'status':'needs_source','actions':[],
                    'registry':{'objects':[],'facts':[],'relations':[]},'questions':['source needed']}
    client=Client()
    result=module.run_pilot(reader,client,{},tmp_path/'run',max_calls=2)
    assert client.calls==2
    assert reader.observations==[]
    assert result['stop_reason']=='requires_source_or_decision'
    assert 'status' not in __import__('json').loads((tmp_path/'run/response_001.json').read_text())


def test_done_with_unread_visual_question_returns_to_reading(tmp_path):
    module=load_pilot()
    doc=pymupdf.open()
    doc.new_page()
    source=tmp_path/'source.pdf'
    doc.save(source)
    doc.close()
    reader=module.Reader({'target':source},tmp_path/'observations')
    class Client:
        last_response_metadata={}
        def __init__(self): self.calls=0
        def complete_json(self,messages):
            self.calls+=1
            if self.calls==1:
                return {'status':'done','actions':[], 'registry':{'objects':[],'facts':[],'relations':[]},
                        'questions':['Типы опор на плане не расшифрованы; требуется визуальная проверка']}
            assert 'premature_completion' in str(messages)
            return {'status':'needs_source','actions':[], 'registry':{'objects':[],'facts':[],'relations':[]},
                    'questions':['Необходимо внешнее решение редакции']}
    client=Client()
    result=module.run_pilot(reader,client,{},tmp_path/'run',max_calls=2)
    assert client.calls==2
    assert result['stop_reason']=='requires_source_or_decision'


def test_search_readings_finds_saved_ocr_without_new_ocr_or_example_leak(tmp_path):
    module=load_pilot()
    source=tmp_path/'scan.pdf'
    with pymupdf.open() as doc:
        doc.new_page()
        doc.save(source)
    class OCRFixture:
        def __init__(self): self.calls=0
        def recognize(self,path,*,page,config):
            self.calls+=1
            return [{'text':'CABINET SOURCE' if self.calls==1 else 'CABINET EXAMPLE',
                     'bbox_px':[0,0,100,20],'score':0.9}]
    ocr=OCRFixture()
    reader=module.Reader({'target':source,'example':source},tmp_path/'observations',ocr=ocr)
    reading=reader.execute({'tool':'ocr','document':'target','page':1})
    reader.execute({'tool':'ocr','document':'example','page':1})
    result=reader.execute({'tool':'search_readings','document':'target','query':'cabinet'})
    assert len(result['hits'])==1
    assert result['hits'][0]['observation_id']==reading['observation_id']
    assert result['hits'][0]['page']==1 and 'CABINET SOURCE' in result['hits'][0]['text']
    assert 'saved' in result['scope'] and ocr.calls==2
    assert reader.image_count==0
    with pytest.raises(ValueError):
        reader.execute({'tool':'search_readings','document':'target','query':''})


def test_recall_preserves_original_text_and_geometry_without_new_reading(tmp_path):
    module=load_pilot()
    source=tmp_path/'source.pdf'
    with pymupdf.open() as doc:
        doc.new_page().insert_text((30,40),'SOURCE 71\nCABINET ALPHA')
        doc.save(source)
    reader=module.Reader({'target':source,'example':source},tmp_path/'observations')
    original=reader.execute({'tool':'text','document':'target','page':1})
    recalled=reader.execute({'tool':'recall','document':'target','observation_id':original['observation_id']})
    assert recalled['text']==original['text'] and recalled['blocks']==original['blocks']
    assert recalled['source']==original['source']
    assert recalled['observation_id']!=original['observation_id']
    assert recalled['recalled_from']==original['observation_id']
    assert 'not independent' in recalled['scope']
    recalled['blocks'][0]['text']='MUTATED COPY'
    assert original['blocks'][0]['text']!='MUTATED COPY'
    for document,identity in [('example',original['observation_id']),('target','observation:99')]:
        with pytest.raises(ValueError):
            reader.execute({'tool':'recall','document':document,'observation_id':identity})
    original['source']['document_sha256']='0'*64
    with pytest.raises(ValueError,match='changed'):
        reader.execute({'tool':'recall','document':'target','observation_id':original['observation_id']})
    assert reader.image_count==0


def test_zoom_translates_local_image_region_to_original_page_pixels(tmp_path):
    module=load_pilot()
    from PIL import Image
    source=tmp_path/'source.pdf'
    with pymupdf.open() as doc:
        page=doc.new_page(width=400,height=400)
        page.draw_rect(pymupdf.Rect(200,200,300,300),fill=(1,0,0))
        doc.save(source)
    reader=module.Reader({'target':source,'example':source},tmp_path/'observations')
    parent=reader.execute({'tool':'image','document':'target','page':1,'region':[0.25,0.25,0.75,0.75]})
    zoom=reader.execute({'tool':'zoom','document':'target','observation_id':parent['observation_id'],
                         'region':[0.5,0.5,1,1]})
    assert zoom['source']['region_normalized']==[0.5,0.5,0.75,0.75]
    assert zoom['source']['reference_observation_id']==parent['observation_id']
    assert zoom['source']['region_on_reference']==[0.5,0.5,1,1]
    with pymupdf.open(source) as doc:
        expected=doc[0].get_pixmap(matrix=pymupdf.Matrix(200/72,200/72),clip=pymupdf.Rect(200,200,300,300))
    import hashlib
    assert zoom['image_sha256']==hashlib.sha256(expected.tobytes('png')).hexdigest()
    with Image.open(zoom['image_path']) as image:
        assert image.getpixel((image.width//2,image.height//2))==(255,0,0)
    with pytest.raises(ValueError):
        reader.execute({'tool':'zoom','document':'example','observation_id':parent['observation_id'],
                        'region':[0,0,1,1]})


def test_recall_image_resends_verified_bytes_without_spending_render_budget(tmp_path):
    module=load_pilot()
    source=tmp_path/'source.pdf'
    with pymupdf.open() as doc:
        doc.new_page().insert_text((30,40),'SOURCE IMAGE')
        doc.save(source)
    reader=module.Reader({'target':source},tmp_path/'observations')
    image=reader.execute({'tool':'image','document':'target','page':1,'region':[0,0,1,0.5]})
    before=reader.image_count
    recalled=reader.execute({'tool':'recall','document':'target','observation_id':image['observation_id']})
    assert recalled['image_path']==image['image_path']
    assert recalled['image_sha256']==module.digest(Path(recalled['image_path']))
    assert recalled['source']==image['source'] and recalled['origin_tool']=='image'
    assert reader.image_count==before
    Path(image['image_path']).write_bytes(b'TAMPERED FIXTURE')
    with pytest.raises(ValueError,match='changed'):
        reader.execute({'tool':'recall','document':'target','observation_id':image['observation_id']})


def test_recall_of_ocr_keeps_local_crop_identity(tmp_path):
    module=load_pilot()
    source=tmp_path/'source.pdf'
    with pymupdf.open() as doc:
        doc.new_page().insert_text((30,40),'SOURCE 71')
        doc.save(source)
    class OCRFixture:
        def recognize(self,path,*,page,config):
            return [{'text':'OCR observation','bbox_px':[0,0,10,10],'score':0.9}]
    reader=module.Reader({'target':source},tmp_path/'observations',ocr=OCRFixture())
    ocr=reader.execute({'tool':'ocr','document':'target','page':1})
    assert ocr['coordinate_namespace']=='crop_local_pixels'
    assert Path(ocr['local_image_path']).is_file()
    recalled=reader.execute({'tool':'recall','document':'target','observation_id':ocr['observation_id']})
    assert recalled['origin_tool']=='ocr'
    assert recalled['local_image_path']==ocr['local_image_path']
    assert recalled['local_image_sha256']==ocr['local_image_sha256']
    assert module.digest(Path(recalled['local_image_path']))==recalled['local_image_sha256']


def test_zoom_and_recall_reject_partially_shaped_or_missing_image_seed(tmp_path):
    module=load_pilot()
    source=tmp_path/'source.pdf'
    with pymupdf.open() as doc:
        doc.new_page().insert_text((30,40),'SOURCE 71')
        doc.save(source)
    with pymupdf.open(source) as doc:
        pix=doc[0].get_pixmap(matrix=pymupdf.Matrix(2,2))
    seeded=tmp_path/'seeded.png'
    seeded.write_bytes(pix.tobytes('png'))
    complete={'observation_id':'observation:9','tool':'image',
              'image_path':str(seeded.resolve()),'image_sha256':module.digest(seeded),
              'dimensions':[pix.width,pix.height],
              'source':{'document':'target','document_sha256':module.digest(source),
                        'page':1,'region_normalized':[0,0,1,1]}}
    zoom={'tool':'zoom','document':'target','observation_id':'observation:9','region':[0.25,0.25,0.75,0.75]}
    recall={'tool':'recall','document':'target','observation_id':'observation:9'}
    reader=module.Reader({'target':source},tmp_path/'observations')
    geometryless=dict(complete,source={k:v for k,v in complete['source'].items()
                                        if k not in ('page','region_normalized')})
    reader.observations=[geometryless]
    with pytest.raises(ValueError,match='geometry'):
        reader.execute(zoom)
    reader.observations=[dict(complete)]
    seeded.unlink()
    with pytest.raises(ValueError,match='missing or unreadable'):
        reader.execute(zoom)
    with pytest.raises(ValueError,match='missing or unreadable'):
        reader.execute(recall)
    identityless={k:v for k,v in complete.items() if k not in ('image_path','image_sha256')}
    reader.observations=[identityless]
    with pytest.raises(ValueError,match='identity'):
        reader.execute(zoom)
    with pytest.raises(ValueError,match='identity'):
        reader.execute(recall)
