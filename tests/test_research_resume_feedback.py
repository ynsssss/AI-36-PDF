"""Offline continuation feedback, including the actual pilot CLI handler."""
import hashlib
import json
import sys

import pymupdf
import pytest

pytest.importorskip('scripts.run_delta_research_pilot')

from scripts import run_delta_research_pilot as runner


def test_failed_tail_checkpoint_keeps_previous_pending_feedback(tmp_path):
    (tmp_path/'run').mkdir()
    expected=[{'error':'Image limit reached','action':{'tool':'image','document':'target','page':1}}]
    (tmp_path/'run/checkpoint_001.json').write_text(json.dumps({'feedback':expected}))
    (tmp_path/'run/checkpoint_002.json').write_text(json.dumps({'failure_type':'ValueError'}))
    (tmp_path/'seed_feedback.json').write_text(json.dumps([{'error':'older input'}]))
    assert runner.resume_feedback(tmp_path)==expected


def test_explicit_empty_feedback_does_not_resurrect_consumed_errors(tmp_path):
    (tmp_path/'run').mkdir()
    (tmp_path/'run/checkpoint_001.json').write_text(json.dumps({'feedback':[{'error':'old'}]}))
    (tmp_path/'run/checkpoint_002.json').write_text(json.dumps({'feedback':[]}))
    (tmp_path/'run/checkpoint_003.json').write_text(json.dumps({'failure_type':'ValueError'}))
    (tmp_path/'seed_feedback.json').write_text(json.dumps([{'error':'older input'}]))
    assert runner.resume_feedback(tmp_path)==[]


def test_zero_call_feedback_uses_own_seed_before_ancestor(tmp_path):
    parent=tmp_path/'parent'
    (parent/'run').mkdir(parents=True)
    (parent/'run/checkpoint_001.json').write_text(json.dumps({'feedback':[{'error':'ancestor'}]}))
    child=tmp_path/'child'
    child.mkdir()
    expected=[{'info':'image_budget_extended','prepared_image_limit':14}]
    (child/'seed_feedback.json').write_text(json.dumps(expected))
    (child/'input_manifest.json').write_text(json.dumps({'source_run':str(parent)}))
    assert runner.resume_feedback(child)==expected


def test_feedback_can_follow_ancestor_but_rejects_cycles_and_bad_shape(tmp_path):
    parent=tmp_path/'parent'
    (parent/'run').mkdir(parents=True)
    expected=[{'error':'unresolved_active_goal'}]
    (parent/'run/checkpoint_001.json').write_text(json.dumps({'feedback':expected}))
    child=tmp_path/'child'
    child.mkdir()
    (child/'input_manifest.json').write_text(json.dumps({'source_run':str(parent)}))
    assert runner.resume_feedback(child)==expected
    (parent/'run/checkpoint_001.json').write_text(json.dumps({'feedback':'not a list'}))
    with pytest.raises(ValueError,match='feedback'):
        runner.resume_feedback(child)
    (parent/'run/checkpoint_001.json').write_text(json.dumps({'failure_type':'ValueError'}))
    (parent/'input_manifest.json').write_text(json.dumps({'source_run':str(child)}))
    with pytest.raises(ValueError,match='Cyclic'):
        runner.resume_feedback(child)


def test_pilot_cli_forwards_feedback_after_failed_checkpoint_without_loading_env(tmp_path,monkeypatch):
    source=tmp_path/'source.pdf'
    with pymupdf.open() as doc:
        doc.new_page().insert_text((20,30),'SYNTHETIC SOURCE')
        doc.save(source)
    digest=hashlib.sha256(source.read_bytes()).hexdigest()
    prior=tmp_path/'prior'
    (prior/'run').mkdir(parents=True)
    model='z-ai/glm-5.3-flash'
    base_url='https://example.invalid'
    manifest={'inputs':{name:{'path':str(source),'sha256':digest} for name in ('target','example')},
              'model':model,'base_url':base_url,'schema':{'properties':{'delta':{}}},
              'max_prompt_tokens':100000,'max_completion_tokens':6000,'max_calls':1}
    registry={'objects':[],'facts':[],'relations':[]}
    (prior/'input_manifest.json').write_text(json.dumps(manifest))
    (prior/'context.json').write_text(json.dumps({'task':'fixture'}))
    (prior/'run/result.json').write_text(json.dumps({'revision':0,'registry':registry,
        'prompt_tokens':0,'completion_tokens':0,'calls':0}))
    expected=[{'error':'Image limit reached','action':{'tool':'image','document':'target','page':1}}]
    (prior/'run/checkpoint_001.json').write_text(json.dumps({'observations_added':[],'feedback':expected}))
    (prior/'run/checkpoint_002.json').write_text(json.dumps({'failure_type':'ValueError'}))
    calls=[]
    class OfflineClient:
        last_response_metadata={}
        def __init__(self,config,**kwargs): pass
        def complete_json(self,messages):
            payload=json.loads(messages[1]['content'][0]['text'])
            assert payload['feedback']==expected
            calls.append(payload)
            return {'status':'needs_source','actions':[],'questions':['Fixture needs another source'],
                    'delta':{'base_revision':0,'objects':[],'facts':[],'relations':[]}}
    config=runner.OpenRouterConfig('synthetic-key',model,base_url,10)
    monkeypatch.setattr(runner,'PilotClient',OfflineClient)
    monkeypatch.setattr(runner,'load_local_env',lambda path:None)
    monkeypatch.setattr(runner.OpenRouterConfig,'from_env',lambda:config)
    monkeypatch.setenv('OPENROUTER_API_KEY','fixture-only')
    output=tmp_path/'new_run'
    monkeypatch.setattr(sys,'argv',['pilot','--source',str(prior),'--output',str(output),
                                    '--allow-external-source-images'])
    assert runner.main()==2
    assert len(calls)==1
    assert json.loads((output/'seed_feedback.json').read_text())==expected
    assert json.loads((output/'run/result.json').read_text())['stop_reason']=='requires_source_or_decision'
