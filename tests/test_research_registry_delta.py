"""Offline contract for incremental pilot memory, not semantic fact admission."""
from copy import deepcopy
import pytest

pytest.importorskip('spikes.agentic_research_loop')
pytest.importorskip('spikes.research_registry_delta')
pytest.importorskip('scripts.run_delta_research_pilot')


def test_delta_add_and_update_preserve_prior_checkpoint_and_unchanged_facts():
    from spikes.research_registry_delta import apply_delta
    old={'revision':0,'registry':{'objects':[{'id':'support1','type':'support'}],
         'facts':[{'id':'f1','object':'support1','value':'old','evidence_ids':['o1']}], 'relations':[]}}
    frozen=deepcopy(old)
    result=apply_delta(old,{'base_revision':0,'objects':[],
        'facts':[{'id':'f2','object':'support1','value':'new','evidence_ids':['o2']}],
        'relations':[]},known_observations={'o1','o2'})
    assert old==frozen
    assert result['revision']==1
    assert [f['id'] for f in result['registry']['facts']]==['f1','f2']
    assert result['registry']['facts'][0]==old['registry']['facts'][0]
    assert result['changed_ids']=={'objects':[],'facts':['f2'],'relations':[]}
    updated=apply_delta(result,{'base_revision':1,'objects':[],
        'facts':[{'id':'f2','object':'support1','value':'updated','evidence_ids':['o2']}],
        'relations':[]},known_observations={'o1','o2'})
    assert result['registry']['facts'][1]['value']=='new'
    assert updated['registry']['facts'][1]['value']=='updated'
    assert updated['admission_status']=='proposals_only_not_export_authority'


def test_delta_bad_citation_is_quarantined_without_erasing_previous_item():
    from spikes.research_registry_delta import apply_delta
    old={'revision':4,'registry':{'objects':[{'id':'support1'}],
         'facts':[{'id':'f1','object':'support1','value':'verified locator only','evidence_ids':['o1']}], 'relations':[]}}
    result=apply_delta(old,{'base_revision':4,'objects':[], 'facts':[
        {'id':'f1','object':'support1','value':'forged replacement','evidence_ids':['unknown']},
        {'id':'f2','object':'support1','value':'valid sibling','evidence_ids':['o1']}],
        'relations':[]},known_observations={'o1'})
    assert result['registry']['facts'][0]==old['registry']['facts'][0]
    assert len(result['registry']['facts'])==2
    assert result['rejected_proposals'][0]['proposal']['id']=='f1'
    unchanged=apply_delta(result,{'base_revision':5,'objects':[],'facts':[],
                                  'relations':[]},known_observations={'o1'})
    assert unchanged['rejected_proposals']==result['rejected_proposals']
    corrected=apply_delta(unchanged,{'base_revision':6,'objects':[],
        'facts':[{'id':'f1','object':'support1','value':'corrected','evidence_ids':['o1']}],
        'relations':[]},known_observations={'o1'})
    assert corrected['rejected_proposals']==[]
    assert corrected['registry']['facts'][1]['id']=='f2'
    assert unchanged['rejected_proposals'][0]['proposal']['value']=='forged replacement'


def test_delta_rejects_stale_revision_duplicate_ids_and_unknown_object():
    from spikes.research_registry_delta import apply_delta
    old={'revision':1,'registry':{'objects':[], 'facts':[], 'relations':[]}}
    delta={'base_revision':0,'objects':[], 'facts':[], 'relations':[]}
    with pytest.raises(ValueError,match='revision'):
        apply_delta(old,delta,known_observations=set())
    delta['base_revision']=1
    delta['objects']=[{'id':'same'},{'id':'same'}]
    with pytest.raises(ValueError,match='Duplicate'):
        apply_delta(old,delta,known_observations=set())
    delta['objects']=[]
    delta['facts']=[{'id':'f1','object':'missing','evidence_ids':['o1']}]
    result=apply_delta(old,delta,known_observations={'o1'})
    assert result['registry']['facts']==[]
    assert result['rejected_proposals'][0]['reason']=='unknown_object'


@pytest.mark.parametrize('include_bad',[False,True])
def test_controller_applies_deltas_and_keeps_unchanged_memory(tmp_path,include_bad):
    from spikes.agentic_document_research_pilot import Reader
    from spikes.agentic_research_loop import run_pilot
    import pymupdf
    import json
    source=tmp_path/'source.pdf'
    doc=pymupdf.open()
    doc.new_page().insert_text((20,30),'SOURCE 71')
    doc.save(source)
    doc.close()
    reader=Reader({'target':source},tmp_path/'observations')
    seed_observation=reader.execute({'tool':'text','document':'target','page':1})
    seed={'revision':1,'registry':{'objects':[{'id':'s1','type':'support','name':'local support'}],
         'facts':[{'id':'f1','object':'s1','value':'old','evidence_ids':['observation:1']}],'relations':[]}}
    class Client:
        last_response_metadata={}
        def __init__(self): self.calls=0
        def complete_json(self,messages):
            self.calls+=1
            if self.calls==1:
                assert 'base_revision' in str(messages)
                facts=[{'id':'f2','object':'s1','value':'new','evidence_ids':['observation:1']}]
                if include_bad: facts.append({'id':'bad','object':'s1','value':'invented','evidence_ids':['missing']})
                return {'status':'continue','actions':[], 'questions':[],
                        'delta':{'base_revision':1,'objects':[],
                        'facts':facts, 'relations':[]}}
            assert '"revision": 2' in str(messages)
            return {'status':'done','actions':[], 'questions':[],
                    'delta':{'base_revision':2,'objects':[], 'facts':[], 'relations':[]}}
    result=run_pilot(reader,Client(),{},tmp_path/'run',max_calls=2,delta_mode=True,
                     seed_state=seed,seed_observations=[seed_observation])
    assert [f['id'] for f in result['registry']['facts']]==['f1','f2']
    assert result['revision']==3
    assert len(seed['registry']['facts'])==1
    assert json.loads((tmp_path/'run/checkpoint_001.json').read_text())['registry_state']['revision']==2
    assert result['stop_reason']==('completed_with_unaccepted_proposals' if include_bad else 'completed')
    if include_bad:
        assert result['rejected_proposals'][0]['proposal']['id']=='bad'
        memory={'revision':result['revision'],'registry':result['registry'],
                'rejected_proposals':result['rejected_proposals']}
        limited=run_pilot(reader,Client(),{},tmp_path/'limited',max_calls=0,delta_mode=True,
                           seed_state=memory,seed_observations=[seed_observation])
        assert limited['rejected_proposals']==result['rejected_proposals']


def test_delta_transport_schema_requires_revision_and_not_full_registry():
    from spikes.agentic_document_research_pilot import delta_research_schema
    from jsonschema import validate, ValidationError
    schema=delta_research_schema()
    valid={'status':'done','actions':[], 'questions':[],
           'delta':{'base_revision':1,'objects':[], 'facts':[], 'relations':[]}}
    validate(valid,schema)
    bad=deepcopy(valid)
    del bad['delta']['base_revision']
    with pytest.raises(ValidationError): validate(bad,schema)
    assert 'registry' not in schema['properties']


def test_compact_continuation_indexes_old_map_and_keeps_small_source_excerpt(tmp_path):
    import json
    import pymupdf
    from spikes.agentic_document_research_pilot import Reader
    from spikes.agentic_research_loop import run_pilot
    source=tmp_path/'source.pdf'
    with pymupdf.open() as doc:
        doc.new_page().insert_text((20,30),'SOURCE 71')
        doc.save(source)
    reader=Reader({'target':source},tmp_path/'observations')
    observations=[reader.execute({'tool':'map','document':'target'}),
                  reader.execute({'tool':'text','document':'target','page':1})]
    class Client:
        last_response_metadata={}
        def complete_json(self,messages):
            payload=json.loads(messages[1]['content'][0]['text'])
            mapped,read=payload['observations']
            assert 'pages' not in mapped
            assert mapped['page_count']==1
            assert read['source_excerpt']=='SOURCE 71\n'
            assert 'text' not in read
            return {'status':'done','actions':[],'questions':[],
                    'delta':{'base_revision':0,'objects':[],'facts':[],'relations':[]}}
    result=run_pilot(reader,Client(),{'_compact_delta':True},tmp_path/'run',max_calls=1,
                     delta_mode=True,seed_observations=observations)
    assert result['stop_reason']=='completed'
    assert observations[0]['pages'][0]['preview']=='SOURCE 71\n'


@pytest.mark.parametrize('defect',['unknown_citation','unknown_object','missing_revision','unknown_document'])
def test_controller_rejects_invalid_seed_before_client_or_output(tmp_path,defect):
    import pymupdf
    from spikes.agentic_document_research_pilot import Reader
    from spikes.agentic_research_loop import run_pilot
    source=tmp_path/'source.pdf'
    with pymupdf.open() as doc:
        doc.new_page().insert_text((20,30),'SOURCE 71')
        doc.save(source)
    reader=Reader({'target':source},tmp_path/'observations')
    observation=reader.execute({'tool':'text','document':'target','page':1})
    state={'revision':1,'registry':{'objects':[{'id':'s1','type':'support'}],
           'facts':[{'id':'f1','object':'s1','value':'old','evidence_ids':['observation:1']}],
           'relations':[]}}
    if defect=='unknown_citation': state['registry']['facts'][0]['evidence_ids']=['observation:99']
    elif defect=='unknown_object': state['registry']['facts'][0]['object']='missing'
    elif defect=='missing_revision': del state['revision']
    else: observation['source']={'document':'unregistered','document_sha256':None}
    class Client:
        def complete_json(self,messages):
            pytest.fail('Invalid memory must not reach the provider')
    output=tmp_path/'run'
    with pytest.raises(ValueError):
        run_pilot(reader,Client(),{},output,delta_mode=True,seed_state=state,
                  seed_observations=[observation])
    assert not output.exists()


def test_object_type_replacement_cannot_reinterpret_existing_facts():
    from spikes.research_registry_delta import apply_delta
    state={'revision':1,'registry':{'objects':[{'id':'s1','type':'support','name':'pole'}],
           'facts':[{'id':'f1','object':'s1','value':'old','evidence_ids':['o1']}],
           'relations':[]}}
    delta={'base_revision':1,'objects':[{'id':'s1','type':'material','name':'wire'},
                                      {'id':'s2','type':'support','name':'second pole'}],
           'facts':[{'id':'f2','object':'s2','value':'sibling','evidence_ids':['o1']}],
           'relations':[]}
    result=apply_delta(state,delta,known_observations={'o1'})
    assert result['registry']['objects'][0]==state['registry']['objects'][0]
    assert result['rejected_proposals'][0]['reason']=='object_type_change'
    assert result['registry']['facts'][1]['id']=='f2'
    assert result['changed_ids']['objects']==['s2']


def test_parent_focus_is_a_source_reading_task_not_a_supplied_target_answer():
    from scripts.run_delta_research_pilot import parent_focus_context
    original={'notes':'Keep alternatives.','example_cells':[{'value':'example'}]}
    focused=parent_focus_context(original)
    assert original['notes']=='Keep alternatives.'
    assert focused['example_cells']==original['example_cells']
    assert 'индивидуаль' in focused['notes'] and 'фрагмент' in focused['notes']
    assert 'не связь' in focused['notes']
    assert all(token not in focused['notes'] for token in ('№1','7161756','28 м','НКУ'))


def test_zero_call_continuation_keeps_pending_ocr_instead_of_resending_old_images(tmp_path):
    import json
    from scripts.run_delta_research_pilot import pending_observation_ids
    parent=tmp_path/'parent'
    (parent/'run').mkdir(parents=True)
    (parent/'run/checkpoint_001.json').write_text(json.dumps({'observations_added':['observation:3']}))
    child=tmp_path/'zero_calls'
    child.mkdir()
    (child/'input_manifest.json').write_text(json.dumps({'source_run':str(parent)}))
    observations=[{'observation_id':'observation:1','tool':'image'},
                  {'observation_id':'observation:2','tool':'image'},
                  {'observation_id':'observation:3','tool':'ocr'}]
    assert pending_observation_ids(child,observations)==['observation:3']
    (parent/'run/checkpoint_002.json').write_text(json.dumps({'failure_type':'ValueError'}))
    assert pending_observation_ids(child,observations)==['observation:3']


def test_exhausted_budget_requires_explicit_bounded_extension():
    from scripts.run_delta_research_pilot import continuation_budget
    manifest={'schema':{'properties':{'delta':{}}},'max_prompt_tokens':100,
              'max_completion_tokens':10,'max_calls':1}
    previous={'prompt_tokens':100,'completion_tokens':10,'calls':1}
    with pytest.raises(ValueError,match='exhausted'):
        continuation_budget(manifest,previous)
    assert continuation_budget(manifest,previous,additional_input=200,
                               additional_output=20,extra_calls=2)==(200,20,2)
    with pytest.raises(ValueError):
        continuation_budget(manifest,previous,additional_output=12001)


@pytest.mark.parametrize('defect',['stale_revision','duplicate_id'])
def test_controller_repairs_one_invalid_delta_without_mutating_memory(tmp_path,defect):
    import json
    import pymupdf
    from spikes.agentic_document_research_pilot import Reader
    from spikes.agentic_research_loop import run_pilot
    source=tmp_path/'source.pdf'
    with pymupdf.open() as doc:
        doc.new_page().insert_text((20,30),'SOURCE 71')
        doc.save(source)
    reader=Reader({'target':source},tmp_path/'observations')
    observation=reader.execute({'tool':'text','document':'target','page':1})
    fact={'id':'f1','object':'s1','value':'old','evidence_ids':['observation:1']}
    seed={'revision':1,'registry':{'objects':[{'id':'s1'}],'facts':[fact],'relations':[]}}
    class Client:
        last_response_metadata={}
        def __init__(self): self.calls=0
        def complete_json(self,messages):
            self.calls+=1
            delta={'base_revision':1,'objects':[],'facts':[],'relations':[]}
            if self.calls==1:
                if defect=='stale_revision': delta['base_revision']=0
                else: delta['facts']=[fact,fact]
                return {'status':'continue','actions':[{'tool':'text','document':'target','page':1}],
                        'questions':[],'delta':delta}
            payload=json.loads(messages[1]['content'][0]['text'])
            assert payload['revision']==1 and payload['registry']==seed['registry']
            assert payload['feedback'][0]['error']=='invalid_delta_contract'
            return {'status':'done','actions':[],'questions':[],'delta':delta}
    result=run_pilot(reader,Client(),{},tmp_path/'run',max_calls=2,delta_mode=True,
                     seed_state=seed,seed_observations=[observation])
    assert result['stop_reason']=='completed' and result['calls']==2
    assert result['revision']==2 and result['registry']==seed['registry']
    assert reader.serial==1
    assert json.loads((tmp_path/'run/checkpoint_001.json').read_text())['rejected_delta_contract']


def test_reading_navigation_actions_are_in_registered_provider_schema():
    from spikes.agentic_document_research_pilot import delta_research_schema
    from jsonschema import validate,ValidationError
    envelope={'status':'continue','questions':[],
              'actions':[{'tool':'search_readings','document':'target','query':'cabinet'},
                         {'tool':'recall','document':'target','observation_id':'observation:1'},
                         {'tool':'zoom','document':'target','observation_id':'observation:1','region':[0,0,0.5,0.5]}],
              'delta':{'base_revision':0,'objects':[],'facts':[],'relations':[]}}
    validate(envelope,delta_research_schema())
    envelope['actions'][1]['path']='/etc/passwd'
    with pytest.raises(ValidationError): validate(envelope,delta_research_schema())


def test_active_goal_survives_compaction_and_drives_cached_reading_loop(tmp_path):
    import json
    import pymupdf
    from scripts.run_delta_research_pilot import parent_focus_context
    from spikes.agentic_document_research_pilot import Reader
    from spikes.agentic_research_loop import run_pilot
    source=tmp_path/'source.pdf'
    with pymupdf.open() as doc:
        doc.new_page().insert_text((20,30),'CABINET ALPHA SOURCE 71')
        doc.save(source)
    reader=Reader({'target':source},tmp_path/'observations')
    original=reader.execute({'tool':'text','document':'target','page':1})
    context=parent_focus_context({'_compact_delta':True})
    assert context['active_goal']['id']=='individual_parent'
    class Client:
        last_response_metadata={}
        def __init__(self): self.calls=0
        def complete_json(self,messages):
            self.calls+=1
            payload=json.loads(messages[1]['content'][0]['text'])
            assert payload['active_goal']==context['active_goal']
            assert 'search_readings' in messages[0]['content'] and 'recall' in messages[0]['content']
            if self.calls==1:
                actions=[{'tool':'search_readings','document':'target','query':'cabinet'}]
            elif self.calls==2:
                assert payload['observations'][-1]['hits'][0]['observation_id']==original['observation_id']
                actions=[{'tool':'recall','document':'target','observation_id':original['observation_id']}]
            else:
                assert payload['observations'][-1]['text']==original['text']
                assert payload['observations'][-1]['recalled_from']==original['observation_id']
                actions=[]
            return {'status':'continue' if actions else 'needs_source','actions':actions,
                    'questions':[],'delta':{'base_revision':self.calls-1,'objects':[],'facts':[],'relations':[]}}
    result=run_pilot(reader,Client(),context,tmp_path/'run',max_calls=3,delta_mode=True,
                     seed_observations=[original])
    assert result['calls']==3 and reader.serial==3
    assert result['stop_reason']=='requires_source_or_decision'


@pytest.mark.parametrize('alternatives,correct_after_followup',[
    (None,False),(['leader still needs checking'],False),(['leader still needs checking'],True)])
def test_active_parent_goal_cannot_close_with_its_own_unresolved_alternative(tmp_path,alternatives,correct_after_followup):
    import json
    import pymupdf
    from spikes.agentic_document_research_pilot import Reader
    from spikes.agentic_research_loop import run_pilot
    source=tmp_path/'source.pdf'
    with pymupdf.open() as doc:
        doc.new_page().insert_text((20,30),'SOURCE SCENE')
        doc.save(source)
    reader=Reader({'target':source},tmp_path/'observations')
    reading=reader.execute({'tool':'text','document':'target','page':1})
    registry={'objects':[{'id':'c1','type':'cabinet'},{'id':'p1','type':'support'}],
              'facts':[],'relations':[{'id':'r1','object':'c1','parent':'p1','field':'монтаж',
                 'evidence_ids':[reading['observation_id']],'alternatives':alternatives}]}
    class Client:
        last_response_metadata={}
        def __init__(self): self.calls=0
        def complete_json(self,messages):
            self.calls+=1
            if self.calls==2:
                payload=json.loads(messages[1]['content'][0]['text'])
                assert payload['feedback'][0]['error']=='unresolved_active_goal'
            relations=[]
            if self.calls==2 and correct_after_followup:
                relations=[{**registry['relations'][0],'alternatives':None}]
            return {'status':'done' if self.calls==1 or correct_after_followup else 'needs_source','actions':[],
                    'questions':[] if self.calls==1 or correct_after_followup else ['Need explicit leader'],
                    'delta':{'base_revision':self.calls-1,'objects':[],'facts':[],'relations':relations}}
    result=run_pilot(reader,Client(),{'active_goal':{'id':'individual_parent','subject_ids':['c1']}},
                     tmp_path/'run',max_calls=2,delta_mode=True,
                     seed_state={'revision':0,'registry':registry},seed_observations=[reading])
    assert result['stop_reason']==('completed' if alternatives is None or correct_after_followup else 'requires_source_or_decision')
    assert result['calls']==(1 if alternatives is None else 2)
    if correct_after_followup: assert 'goal_gap' not in result


@pytest.mark.parametrize('image_limit,allowed',[(2,False),(3,True)])
@pytest.mark.parametrize('tool',['image','zoom'])
def test_explicit_image_budget_preserves_spent_images_and_resume_feedback(tmp_path,image_limit,allowed,tool):
    import json
    import pymupdf
    from spikes.agentic_document_research_pilot import Reader
    from spikes.agentic_research_loop import run_pilot
    source=tmp_path/'source.pdf'
    with pymupdf.open() as doc:
        doc.new_page().insert_text((20,30),'SOURCE')
        doc.save(source)
    reader=Reader({'target':source},tmp_path/'observations')
    readings=[reader.execute({'tool':'image','document':'target','page':1,'region':[0,0,1,0.5]}),
              reader.execute({'tool':'image','document':'target','page':1,'region':[0,0.5,1,1]})]
    previous_feedback=[{'error':'Image limit reached','action':{'tool':'image','document':'target','page':1}}]
    class Client:
        last_response_metadata={}
        def complete_json(self,messages):
            payload=json.loads(messages[1]['content'][0]['text'])
            assert payload['feedback']==previous_feedback
            assert payload['remaining']['images']==image_limit-len(readings)
            action=({'tool':'image','document':'target','page':1,'region':[0,0,1,0.4]} if tool=='image'
                    else {'tool':'zoom','document':'target','observation_id':readings[0]['observation_id'],'region':[0,0,1,0.4]})
            return {'status':'continue','actions':[action],
                    'questions':[],'delta':{'base_revision':0,'objects':[],'facts':[],'relations':[]}}
    client=Client()
    client.image_limit=image_limit
    result=run_pilot(reader,client,{},tmp_path/'run',max_calls=1,delta_mode=True,
                     seed_observations=readings,seed_feedback=previous_feedback)
    assert result['prepared_external_images']==len(readings)+int(allowed)
    cp=json.loads((tmp_path/'run/checkpoint_001.json').read_text())
    assert bool(cp['observations_added'])==allowed


def test_continue_reparent_refreshes_goal_diagnostics_from_current_registry(tmp_path):
    import json
    import pymupdf
    from spikes.agentic_document_research_pilot import Reader
    from spikes.agentic_research_loop import run_pilot, _parent_goal_gap
    source=tmp_path/'source.pdf'
    with pymupdf.open() as doc:
        doc.new_page().insert_text((20,30),'SYNTHETIC CABINET SHEET 71')
        doc.save(source)
    reader=Reader({'target':source},tmp_path/'observations')
    readings=[reader.execute({'tool':'map','document':'target'}),
              reader.execute({'tool':'text','document':'target','page':1})]
    context={'active_goal':{'id':'individual_parent','subject_ids':['c1']}}
    seed={'revision':0,'registry':{'objects':[
        {'id':'c1','type':'cabinet'},{'id':'pole1','type':'pole'},{'id':'line1','type':'support'}],
        'facts':[],'relations':[{'id':'r6','object':'c1','parent':'pole1','field':'монтаж',
        'evidence_ids':['observation:1'],'alternatives':['line1'],
        'observable_basis':'выноска допускает pole1 или line1'}]}}
    reparented={'id':'r6','object':'c1','parent':'line1','field':'монтаж',
        'evidence_ids':['observation:2'],'alternatives':None,
        'observable_basis':'явная выноска линии 1 на исходном crop'}
    class Client:
        last_response_metadata={}
        def __init__(self): self.calls=0
        def complete_json(self,messages):
            self.calls+=1
            if self.calls==1:
                return {'status':'continue','actions':[],'questions':[],
                        'delta':{'base_revision':0,'objects':[],'facts':[],'relations':[reparented]}}
            payload=json.loads(messages[1]['content'][0]['text'])
            assert payload['revision']==1
            assert payload['registry']['relations'][0]['parent']=='line1'
            return {'status':'needs_source','actions':[],
                    'questions':['нужен исходный лист питающих линий'],
                    'delta':{'base_revision':1,'objects':[],'facts':[],'relations':[]}}
    result=run_pilot(reader,Client(),context,tmp_path/'run',max_calls=2,delta_mode=True,
                     seed_state=seed,seed_observations=readings)
    assert result['calls']==2
    assert result['stop_reason']=='requires_source_or_decision'
    current=result['registry']['relations'][0]
    assert current['parent']=='line1' and not current.get('alternatives')
    assert current['evidence_ids']==['observation:2']
    # Goal diagnostics must reflect the CURRENT registry, not the seed snapshot.
    recomputed=_parent_goal_gap(result['registry'],context['active_goal'])
    assert result.get('goal_gap')==recomputed
    assert result['active_goal_status']==('open' if recomputed else 'model_resolved_pending_admission')


def test_unrelated_feeding_relation_cannot_close_mounting_goal(tmp_path):
    import json
    import pymupdf
    from spikes.agentic_document_research_pilot import Reader
    from spikes.agentic_research_loop import run_pilot
    source=tmp_path/'source.pdf'
    with pymupdf.open() as doc:
        doc.new_page().insert_text((20,30),'SYNTHETIC FEED SCENE 71')
        doc.save(source)
    reader=Reader({'target':source},tmp_path/'observations')
    reading=reader.execute({'tool':'text','document':'target','page':1})
    context={'active_goal':{'id':'individual_parent','subject_ids':['c1']}}
    seed={'revision':0,'registry':{'objects':[{'id':'c1','type':'cabinet'},{'id':'s1','type':'support'}],
        'facts':[],'relations':[{'id':'r_feed','object':'c1','parent':'s1','field':'питание',
        'evidence_ids':[reading['observation_id']],'alternatives':None,
        'observable_basis':'питающая линия от опоры s1; креплением шкафа не является'}]}}
    class Client:
        last_response_metadata={}
        def __init__(self): self.calls=0
        def complete_json(self,messages):
            self.calls+=1
            if self.calls==1:
                return {'status':'done','actions':[],'questions':[],
                        'delta':{'base_revision':0,'objects':[],'facts':[],'relations':[]}}
            payload=json.loads(messages[1]['content'][0]['text'])
            assert payload['feedback'][0]['error']=='unresolved_active_goal'
            return {'status':'needs_source','actions':[],'questions':['нужен чертёж крепления шкафа'],
                    'delta':{'base_revision':1,'objects':[],'facts':[],'relations':[]}}
    result=run_pilot(reader,Client(),context,tmp_path/'run',max_calls=2,delta_mode=True,
                     seed_state=seed,seed_observations=[reading])
    # A feeding relation is not a mounting relation: the goal stays open.
    assert result['active_goal_status']=='open'
    gap=result['goal_gap']
    assert gap['reason']=='individual_parent_missing_or_ambiguous'
    assert gap['subject_id']=='c1'
    assert 'r_feed' not in gap['candidate_relation_ids']
    assert result['stop_reason']=='requires_source_or_decision'


def test_partially_shaped_seeded_image_gets_feedback_not_run_abort(tmp_path):
    import json
    import pymupdf
    from spikes.agentic_document_research_pilot import Reader, digest
    from spikes.agentic_research_loop import run_pilot
    source=tmp_path/'source.pdf'
    with pymupdf.open() as doc:
        doc.new_page().insert_text((30,40),'CABINET 71')
        doc.save(source)
    with pymupdf.open(source) as doc:
        pix=doc[0].get_pixmap(matrix=pymupdf.Matrix(2,2))
    seeded_png=tmp_path/'seeded_crop.png'
    seeded_png.write_bytes(pix.tobytes('png'))
    seed_observation={'observation_id':'observation:9','tool':'image',
        'image_path':str(seeded_png.resolve()),'image_sha256':digest(seeded_png),
        'dimensions':[pix.width,pix.height],
        # Deliberately unshaped: no source.page and no source.region_normalized.
        'source':{'document':'target','document_sha256':digest(source)}}
    seed={'revision':0,'registry':{'objects':[{'id':'cabinet:1','type':'cabinet'}],
        'facts':[],'relations':[]}}
    zoom={'tool':'zoom','document':'target','observation_id':'observation:9','region':[0.25,0.25,0.75,0.75]}
    class Client:
        last_response_metadata={}
        def __init__(self): self.calls=0
        def complete_json(self,messages):
            self.calls+=1
            if self.calls==1:
                return {'status':'continue','actions':[zoom],'questions':[],
                        'delta':{'base_revision':0,'objects':[],'facts':[],'relations':[]}}
            return {'status':'needs_source','actions':[],'questions':['fixture needs source'],
                    'delta':{'base_revision':1,'objects':[],'facts':[],'relations':[]}}
    result=run_pilot(Reader({'target':source},tmp_path/'observations'),Client(),{},
                     tmp_path/'run',max_calls=2,delta_mode=True,
                     seed_state=seed,seed_observations=[seed_observation])
    assert result['stop_reason']=='requires_source_or_decision'
    assert 'failure_type' not in result
    checkpoint=json.loads((tmp_path/'run/checkpoint_001.json').read_text())
    zoom_feedback=[item for item in checkpoint.get('feedback',[])
                   if isinstance(item.get('action'),dict) and item['action'].get('tool')=='zoom']
    assert zoom_feedback and zoom_feedback[0].get('error')
    assert checkpoint.get('observations_added')==[]
