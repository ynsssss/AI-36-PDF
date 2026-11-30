import copy
import json
import pytest
from ai36_pdf.discovery import validate_discovery_response


def evidence():
    return [{'evidence_id':'p1:ocr:0','page':1,'source':'ocr','block_index':0,
             'text':'Опора №1 П11. Монтаж провода СИП 108 м','bbox_px':[0,0,300,20]}]


def item(**changes):
    return dict(entity_type='support',entity_label='№1',existing='new',
                field_key='support.plan_mark',raw_value='П11',unit=None,
                evidence_refs=['p1:ocr:0'],**changes)


def test_prompt_shows_exact_item_shape_and_forbids_dynamic_field_keys():
    from ai36_pdf.discovery import supplement_discovery_messages
    prompt=supplement_discovery_messages(evidence())[0]['content']
    assert '{"entity_type":"support","entity_label":"№1","existing":"unknown","field_key":"support.drawing_label","raw_value":"№1","unit":null,"evidence_refs":["<EVIDENCE_ID>"]}' in prompt
    assert 'literal field_key member, never a dynamic field-name key' in prompt


@pytest.mark.parametrize('prefix',['№','N°','No','Nº','N'])
def test_all_local_label_forms_reject_foreign_support_marks(prefix):
    proposal=item();proposal.update(entity_label=prefix+'1',raw_value='СВ110',field_key='support.pole_mark')
    record=dict(evidence()[0],text=f'Опора {prefix}1 — СВ95; опора {prefix}2 — СВ110')
    valid,bad=validate_discovery_response({'items':[proposal],'questions':[]},[record])
    assert not valid['items'] and bad
    record['text']=f'Опора {prefix}1 — СВ110.'
    valid,bad=validate_discovery_response({'items':[proposal],'questions':[]},[record])
    assert valid['items'] and not bad


@pytest.mark.parametrize('raw',['1.5','1,5','0'])
def test_pole_count_requires_a_positive_integer(raw):
    proposal=item();proposal.update(field_key='support.pole_count',raw_value=raw,unit='шт')
    record=dict(evidence()[0],text=f'Опора №1: {raw} шт стоек')
    valid,bad=validate_discovery_response({'items':[proposal],'questions':[]},[record])
    assert not valid['items'] and bad


@pytest.mark.parametrize('label',['№1','N°1','No 1','Nº1','N 1'])
@pytest.mark.parametrize('punctuation',['.',',',';'])
def test_local_labels_allow_sentence_punctuation_but_not_numeric_substrings(label,punctuation):
    proposal=item();proposal.update(field_key='support.drawing_label',entity_label=label,raw_value=label)
    record=dict(evidence()[0],text=f'Опора {label}{punctuation}')
    valid,bad=validate_discovery_response({'items':[proposal],'questions':[]},[record])
    assert valid['items'] and not bad
    for suffix in ['1','.5',',5']:
        record['text']=f'Опора {label}{suffix}'
        valid,bad=validate_discovery_response({'items':[proposal],'questions':[]},[record])
        assert not valid['items'] and bad


@pytest.mark.parametrize('mark',['СИП-4 4х16','СИП-4 4x16','СИП-2 3x50+54,6','СИП-3 3х(1х70)',
                                 'СИП 2А 3х50+1х54,6','СИП-2А 3x50+1x54,6'])
def test_conductor_designation_must_include_the_complete_source_span(mark):
    proposal=item();proposal.update(entity_type='line',entity_label=None,existing='unknown',
        field_key='conductor.mark',raw_value=mark)
    record=dict(evidence()[0],text=f'Провод {mark}.')
    valid,bad=validate_discovery_response({'items':[proposal],'questions':[]},[record])
    assert valid['items'] and not bad
    proposal['raw_value']=mark.split()[0]
    valid,bad=validate_discovery_response({'items':[proposal],'questions':[]},[record])
    assert not valid['items'] and bad
    if '+' in mark:
        proposal['raw_value']=mark.split('+')[0]
        valid,bad=validate_discovery_response({'items':[proposal],'questions':[]},[record])
        assert not valid['items'] and bad


def test_table_wire_length_needs_its_own_heading_and_adjacent_unit_value():
    proposal=item();proposal.update(entity_type='line',entity_label=None,existing='unknown',
        field_key='length.wire_km',raw_value='108',unit='м')
    record=dict(evidence()[0],text='Длина провода, кабеля(строительная), м\n108м')
    valid,bad=validate_discovery_response({'items':[proposal],'questions':[]},[record])
    assert valid['items'] and not bad
    for source in ['Длина трассы, м\n108м',
                   'Длина провода, кабеля(строительная), м\nОпоры: 108м',
                   'Длина провода, кабеля(строительная), м\n109м\nЛента: 108м']:
        valid,bad=validate_discovery_response({'items':[proposal],'questions':[]},[dict(record,text=source)])
        assert not valid['items'] and bad


def test_positive_pole_count_still_passes():
    proposal=item();proposal.update(field_key='support.pole_count',raw_value='2',unit='шт')
    record=dict(evidence()[0],text='Опора №1: 2 шт стоек')
    valid,bad=validate_discovery_response({'items':[proposal],'questions':[]},[record])
    assert valid['items'] and not bad


def test_literal_discovery_retains_source_and_rejects_inventions():
    response={'items':[item()], 'questions':[]}
    good,bad=validate_discovery_response(response,evidence())
    assert good['items']==response['items'] and not bad
    for key,value in [('raw_value','П12'),('entity_label','№11'),('field_key','geometry.source_x'),
                      ('evidence_refs',['p9:ocr:999'])]:
        altered=copy.deepcopy(response);altered['items'][0][key]=value
        good,bad=validate_discovery_response(altered,evidence())
        assert not good['items'] and bad, key


def test_numeric_substrings_are_not_quotations():
    bad=item();bad.update(entity_type='line',entity_label=None,existing='unknown',
                          field_key='line.nominal_voltage_kv',raw_value='8',unit='м')
    good,rejected=validate_discovery_response({'items':[bad],'questions':[]},evidence())
    assert not good['items'] and rejected


def test_invalid_envelope_is_not_a_silent_empty_result():
    with pytest.raises(ValueError): validate_discovery_response({'items':[]},evidence())


def test_foreign_mark_and_unrelated_corroboration_are_rejected():
    proposal=item();proposal['raw_value']='П1'
    good,bad=validate_discovery_response({'items':[proposal],'questions':[]},evidence())
    assert not good['items'] and bad
    records=evidence()+[dict(evidence()[0],evidence_id='p2:ocr:0',text='Опора №1 неизвестная')]
    proposal=item();proposal['evidence_refs']=['p1:ocr:0','p2:ocr:0']
    good,bad=validate_discovery_response({'items':[proposal],'questions':[]},records)
    assert not good['items'] and bad
    records[0]['text']='Опора №1 A1; опора №2 П11'
    good,bad=validate_discovery_response({'items':[item()],'questions':[]},records)
    assert not good['items'] and bad


def test_label_is_not_a_quantity_and_customer_voltage_is_not_line_voltage():
    proposal=item();proposal.update(field_key='support.pole_count',raw_value='1',unit=None)
    good,bad=validate_discovery_response({'items':[proposal],'questions':[]},evidence())
    assert not good['items'] and bad
    proposal=item();proposal.update(entity_type='line',entity_label=None,existing='unknown',
        field_key='line.nominal_voltage_kv',raw_value='0,23',unit='кВ')
    record=dict(evidence()[0],text='ВЛ 0,4 кВ. Присоединение потребителя 0,23 кВ')
    good,bad=validate_discovery_response({'items':[proposal],'questions':[]},[record])
    assert not good['items'] and bad
    proposal['raw_value']='0,4'
    good,bad=validate_discovery_response({'items':[proposal],'questions':[]},[record])
    assert good['items'] and not bad


def test_checkpoint_replay_does_not_repeat_a_paid_generation(tmp_path):
    from ai36_pdf.discovery import run_discovery
    from ai36_pdf.contracts import build_extracted_document
    doc=build_extracted_document(path='test.pdf',sha256='a'*64,page_count=1,
        pages=[{'page':1,'native_text':{'status':'usable','blocks':[{'text':'ВЛ 0,4 кВ'}]}}])
    class Client:
        calls=0
        def complete_json(self,messages):
            self.calls+=1
            return {'items':[],'questions':[]}
    client=Client()
    first=run_discovery(doc,client,model='offline-test',checkpoint_dir=tmp_path)
    assert run_discovery(doc,client,model='offline-test',checkpoint_dir=tmp_path)==first
    assert client.calls==1
    checkpoint=next(tmp_path.glob('*.json'))
    checkpoint.write_text('{}')
    with pytest.raises(ValueError):run_discovery(doc,client,model='offline-test',checkpoint_dir=tmp_path)
    assert client.calls==1


def test_length_role_rejects_installation_length_as_route_length():
    from ai36_pdf.discovery import validate_discovery_response
    line={'entity_type':'line','entity_label':None,'existing':'unknown',
          'field_key':'length.route_km','raw_value':'108','unit':'м',
          'evidence_refs':['p1:ocr:0']}
    record=dict(evidence()[0],text='Строительство ВЛ 0,4 кВ с проводом СИП L=108 м')
    valid,rejected=validate_discovery_response({'items':[line],'questions':[]},[record])
    assert not valid['items'] and rejected
    record['text']='от оп.19 до участка заявителя протяженностью 0,105 км'
    line.update(raw_value='0,105',unit='км')
    valid,rejected=validate_discovery_response({'items':[line],'questions':[]},[record])
    assert valid['items'] and not rejected


def test_discovery_supplement_is_source_bound_and_reuses_its_checkpoint(tmp_path):
    from ai36_pdf.discovery import run_discovery, run_discovery_supplement, validate_discovery
    from ai36_pdf.contracts import build_extracted_document
    doc=build_extracted_document(path='test.pdf',sha256='a'*64,page_count=1,
        pages=[{'page':1,'ocr':{'status':'success','engine':'PaddleOCR','blocks':[{'text':'ВЛ 0,4 кВ','bbox_px':[0,0,200,20]}]}}])
    record={'evidence_id':'p1:visual_review:crop3','page':1,'source':'visual_review','block_index':None,
            'text':'N°3','bbox_px':[1609.0,768.0,1649.0,794.0],
            'engine':'Hermes multimodal visual review','config':{'crop_sha256':'c'*64,'source_pdf_sha256':'a'*64}}
    class Client:
        config=type('Config',(),{'model':'offline-test','base_url':'https://openrouter.ai/api/v1'})()
        calls=0
        last_response_metadata={'request_id':'offline-request','response_model':'offline-test'}
        def complete_json(self,messages):
            self.calls+=1
            data=json.loads(next(m['content'] for m in messages if m['role']=='user'))
            if data['evidence'][0]['text']=='N°3':
                return {'items':[{'entity_type':'support','entity_label':'N°3','existing':'unknown',
                    'field_key':'support.drawing_label','raw_value':'N°3','unit':None,
                    'evidence_refs':['p1:visual_review:crop3']}], 'questions':[]}
            return {'items':[],'questions':[]}
    client=Client()
    artifact=run_discovery(doc,client,model='offline-test',checkpoint_dir=tmp_path/'base')
    client.calls=0
    merged=run_discovery_supplement(doc,artifact,[record],client,model='offline-test',checkpoint_dir=tmp_path)
    assert validate_discovery(doc,merged)['items'][-1]['entity_label']=='N°3'
    assert client.calls==1 and merged['supplemental_evidence']==[record]
    again=run_discovery_supplement(doc,artifact,[record],client,model='offline-test',checkpoint_dir=tmp_path)
    assert again==merged and client.calls==1
    tampered=copy.deepcopy(merged);tampered['supplemental_evidence'][0]['text']='№5'
    with pytest.raises(ValueError):validate_discovery(doc,tampered)

    from ai36_pdf.discovery import run_discovery
    from ai36_pdf.contracts import build_extracted_document
    doc=build_extracted_document(path='test.pdf',sha256='a'*64,page_count=1,
        pages=[{'page':1,'native_text':{'status':'usable','blocks':[{'text':'ВЛ 0,4 кВ'}]}}])
    class Client:
        calls=0
        def complete_json(self,messages):
            self.calls+=1
            return {'items':[]}
    client=Client()
    for _ in range(2):
        with pytest.raises(ValueError,match='envelope'):
            run_discovery(doc,client,model='offline-test',checkpoint_dir=tmp_path)
    assert client.calls==1 and len(list(tmp_path.glob('*.json')))==1

