"""Explicit multimodal OpenRouter research transport and schemas."""
import json

class PilotClient:
    """Explicit OpenRouter transport; no fallback and no credential artifacts."""
    per_call_output_limit: int
    image_limit = 12
    def __init__(self, config, *, transport=None, schema=None):
        self.config = config
        self.transport = transport
        self.response_schema = schema if schema is not None else research_schema()
        self.input_token_limit = 150000
        self.output_token_limit = 30000
        self.max_output_tokens = 6000
        self.last_response_metadata = {}
        self.last_response_content = None

    def complete_json(self, messages):
        import httpx
        self.last_response_metadata = {'provider':'openrouter','configured_model':self.config.model,
                                       'base_url':self.config.base_url}
        self.last_response_content = None
        body = {'model':self.config.model,'messages':messages,'max_tokens':self.max_output_tokens,
                'response_format':{'type':'json_schema','json_schema':{'name':'research_turn','strict':True,'schema':self.response_schema}},
                'stream':False,'reasoning':{'effort':'low','exclude':True}}
        with httpx.Client(timeout=httpx.Timeout(120,connect=20),follow_redirects=False,
                          transport=self.transport) as client:
            response=client.post(self.config.base_url+'/chat/completions',json=body,
                headers={'Authorization':'Bearer '+self.config.api_key,
                         'User-Agent':'ai36-pdf-research-pilot/0.1','Content-Type':'application/json'})
        self.last_response_metadata['http_status']=response.status_code
        if response.status_code!=200:
            raise ValueError('Provider HTTP status '+str(response.status_code))
        envelope=response.json()
        self.last_response_metadata.update(request_id=envelope.get('id'),response_model=envelope.get('model'),
                                           upstream_provider=envelope.get('provider'),usage=envelope.get('usage') or {})
        choice=envelope['choices'][0]
        self.last_response_metadata['finish_reason']=choice.get('finish_reason')
        self.last_response_content=choice['message'].get('content')
        if choice.get('finish_reason')=='length':
            raise ValueError('Provider generation truncated')
        result=json.loads(self.last_response_content)
        if not isinstance(result,dict): raise ValueError('Expected JSON object')
        return result


def research_schema():
    """Provider-side structure; citations and engineering truth remain local concerns."""
    def object_schema(properties):
        return {'type':'object','properties':properties,'required':list(properties),'additionalProperties':False}
    text={'type':'string'}
    nullable={'type':['string','null']}
    fact={'id':text,'object':text,'field':text,'value':{'type':['string','number','boolean','null']},
          'unit':nullable,'raw':nullable,'evidence_ids':{'type':'array','items':text},'basis':text,
          'alternatives':{'type':['array','null'],'items':text}}
    actions=[]
    for tools,properties in [(['map'],{}),(['overview'],{'start':{'type':'integer'}}),
                             (['search','search_readings'],{'query':text}),
                             (['recall'],{'observation_id':text}),(['text'],{'page':{'type':'integer'}}),
                             (['zoom'],{'observation_id':text,'region':{'type':'array','items':{'type':'number'},'minItems':4,'maxItems':4}}),
                             (['vectors'],{'page':{'type':'integer'},'region':{'type':'array','items':{'type':'number'},'minItems':4,'maxItems':4}}),
                             (['image','ocr'],{'page':{'type':'integer'}}),
                             (['image','ocr'],{'page':{'type':'integer'},'region':{'type':'array','items':{'type':'number'},'minItems':4,'maxItems':4}})]:
        actions.append(object_schema({'tool':{'type':'string','enum':tools},
                                      'document':{'type':'string','enum':['target','example']},**properties}))
    return object_schema({'status':{'type':'string','enum':['continue','done','needs_source']},
        'actions':{'type':'array','items':{'anyOf':actions},'maxItems':10},
        'registry':object_schema({'objects':{'type':'array','items':object_schema({'id':text,'type':text,'name':text})},
            'facts':{'type':'array','items':object_schema(fact)},
            'relations':{'type':'array','items':object_schema({**fact,'parent':nullable,'observable_basis':text})}}),
        'questions':{'type':'array','items':text}})


def delta_research_schema():
    from copy import deepcopy
    schema = deepcopy(research_schema())
    properties = schema['properties']
    delta = properties.pop('registry')
    delta['properties']['base_revision'] = {'type':'integer','minimum':0}
    delta['required'].append('base_revision')
    properties['delta'] = delta
    schema['required'] = ['status','actions','delta','questions']
    return schema
