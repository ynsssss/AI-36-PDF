"""Public CLI review regressions. All sources/discovery are synthetic contracts."""
import contextlib
import hashlib
import io
import json
from pathlib import Path

import pymupdf
import pytest
from PIL import Image
from openpyxl import load_workbook

from ai36_pdf.cli import main
from ai36_pdf.contracts import build_extracted_document
from ai36_pdf.discovery import VERSION, records_for_discovery
from ai36_pdf.engineering_items import extract_engineering_items
from ai36_pdf.llm_batch import _digest

ROOT = Path(__file__).resolve().parents[1]
SHEET = 'ВЛ-0,4кВ'


def _block(text, x, y, width=50):
    return {'text': text, 'bbox_px': [x, y, x+width, y+10]}


def _write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')
    return path


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def public_relation(tmp_path, description, quantity='2', *, prior=False, unit=None, classified=False, sibling=False, dimensional_sibling=False, mode="native", mutate=None):
    """Exercise extraction/discovery validation, completion, mapper and readback."""
    assert not sibling or prior
    assert not dimensional_sibling or sibling
    source = tmp_path/'synthetic.pdf'
    with pymupdf.open() as pdf:
        for index in range(5 if prior else 3):
            page = pdf.new_page()
            page.insert_text((20,20), f'Synthetic relation regression page {index+1}')
        pdf.save(source)
    digest = _sha(source)
    native = [{'text': 'Синтетическая линия', 'bbox_pt': [10,10,250,30]},
              {'text': 'Опора №7 П11', 'bbox_pt': [10,50,250,70]},
              {'text': 'Опора №8 П11', 'bbox_pt': [10,90,250,110]}]
    pages = [{'page': 1, 'render': {'dpi': 150},
              'native_text': {'status': 'usable', 'blocks': native,
                              'text': '\n'.join(b['text'] for b in native)}}]
    mark = 'ES1500' if prior else 'QZ-1'
    unit = unit or ('шт' if prior else 'м')
    if prior:
        render = tmp_path/'render.png'
        Image.new('RGB', (300,100), 'white').save(render)
        crop = tmp_path/'crop.png'
        with Image.open(render) as image:
            image.crop((0,0,250,90)).save(crop)
        for number in (2,3):
            blocks = [_block('План трассы',0,0,100), _block('№7 П11',0,25,220),
                      _block('ES1500-2',20,55,60)]
            if sibling:
                blocks.append(_block('PA1500-4',100,55,60))
            pages.append({'page': number, 'render': {'dpi':150,'path':str(render)},
                          'ocr': {'status':'success','engine':'fixture','blocks':blocks}})
    for number in ((4,5) if prior else (2,3)):
        blocks = [_block('Спецификация',150,0,150), _block('Поз',0,30),
                  _block('Обозначение',40,30,80), _block('Наименование',150,30,140),
                  _block('Ед.',500,30), _block('Кол.',570,30),
                  _block('1',10,70,5), _block(mark,40,70,80),
                  _block(description,150,70,330), _block(unit,510,70,15), _block(quantity,590,70,10)]
        if sibling:
            blocks.extend([_block('2',10,100,5), _block('PA1500',40,100,80),
                           _block('Опора №7: Анкерный зажим',150,100,330),
                           _block('шт',510,100,15), _block('4',590,100,10)])
        if dimensional_sibling:
            blocks.extend([_block('3',10,130,5), _block('QZ-1',40,130,80),
                           _block('Опора №7: крепление',150,130,330),
                           _block('м',510,130,15), _block('0,5',590,130,20)])
        pages.append({'page':number,'render':{'dpi':150},
                      'ocr':{'status':'success','engine':'fixture','blocks':blocks}})
    for page in pages:
        if 'ocr' in page:
            blocks = page['ocr']['blocks']
            if mutate:
                mutate(page, blocks)
            if mode == 'native' or (mode == 'mixed' and page['page'] == 2):
                native_blocks = [{'text':'', 'bbox_pt':[0,0,1,1]}] + [
                    {'text':b['text'], 'bbox_pt':[v*72/150 for v in b['bbox_px']]} for b in blocks]
                page['native_text'] = {'status':'usable', 'blocks':native_blocks,
                    'text':'\n'.join(b['text'] for b in native_blocks)}
                page.pop('ocr')
    doc = build_extracted_document(path=str(source),sha256=digest,page_count=len(pages),pages=pages)
    evidence = records_for_discovery(doc)
    items = [{'entity_type':'line','entity_label':None,'existing':'unknown','field_key':'line.name',
              'raw_value':'Синтетическая линия','unit':None,'evidence_refs':['p1:native_text:0']}]
    for label,index in [('№7',1),('№8',2)]:
        items.append({'entity_type':'support','entity_label':label,'existing':'new',
                      'field_key':'support.drawing_label','raw_value':label,'unit':None,
                      'evidence_refs':[f'p1:native_text:{index}']})
    discovery = {'schema_version':'1.0.0','endpoint':None,'rejected_items':[],
                 'request_hashes':['b'*64], 'covered_evidence_ids':[r['evidence_id'] for r in evidence],
                 'source_document_sha256':digest,'extracted_sha256':_digest(doc),'prompt_version':VERSION,
                 'provider':'offline-test','model':'synthetic-review-regression', 'items':items,'questions':[]}
    metadata = {'schema_version':'1.0.0','source_system':'AIS_KS','source_record_id':'synthetic',
                'retrieved_at':'2026-10-28T00:00:00Z','source_document_sha256':digest,
                'object_id':'synthetic','object_code':'synthetic','pd_id':'synthetic',
                'pd_number':'synthetic','pd_name':'synthetic','file_ids':[],
                'coordinates':{'crs':None,'axis_order':None,'zone':None}, 'oo.plan_comissioning_date':None}
    output = tmp_path/'filled.xlsx'
    args = ['complete', str(_write(tmp_path/'extracted.json',doc)),
            '--metadata', str(_write(tmp_path/'metadata.json',metadata)),
            '--profile', str(ROOT/'artifacts/templates/canonical_template_profile.v7.json'),
            '--template', str(ROOT/'artifacts/templates/canonical_blank.v7.xlsx'),
            '--sheet',SHEET,'--output',str(output),'--pdf-only',
            '--discovery',str(_write(tmp_path/'discovery.json',discovery))]
    if prior:
        records = []
        lookup = {p['page']:p for p in doc['pages']}
        for item in extract_engineering_items(doc)['items']:
            if item['item_kind'] != 'plan_callout':
                continue
            page = lookup[item['page']]
            records.append({'document_sha256':digest,'page':item['page'],'dpi':150,
                            'render_sha256':_sha(render),'crop_path':str(crop),
                            'crop_sha256':_sha(crop),'crop_bbox_px':[0,0,250,90],
                            'parent_reference':item['parent_reference'],'mark_raw':item['mark_raw'],
                            'quantity_raw':item['quantity_raw'],'unit':'шт','verification':'visual_review',
                            'reviewer':'synthetic contract only', 'evidence':[
                                {'text':page['ocr']['blocks'][i]['text'],
                                 'bbox_px':page['ocr']['blocks'][i]['bbox_px']} for i in item['block_indices']]})
        assert len(records) == (4 if sibling else 2)
        args += ['--plan-bindings',str(_write(tmp_path/'bindings.json',{'verified_plan_bindings':records}))]
    if classified:
        page_number = 4 if prior else 2
        semantic_items = [{'mark_raw':mark, 'description_raw':description, 'unit_raw':None,
            'quantity_raw':None, 'parent_entity_id':None, 'scope':'aggregate',
            'category':'supporting', 'evidence_refs':[f'p{page_number}:ocr:7',f'p{page_number}:ocr:8']}]
        if sibling:
            semantic_items.append({'mark_raw':'PA1500','description_raw':'Опора №7: Анкерный зажим',
                'unit_raw':None,'quantity_raw':None,'parent_entity_id':None,'scope':'aggregate',
                'category':'tension','evidence_refs':[f'p{page_number}:ocr:12',f'p{page_number}:ocr:13']})
        semantics={'schema_version':'1.0.0','source_document_sha256':digest,'provider':'openrouter',
            'model':'synthetic-contract-no-provider-call','items':semantic_items,'questions':[]}
        args += ['--engineering-semantics',str(_write(tmp_path/'semantics.json',semantics))]
    with contextlib.redirect_stdout(io.StringIO()):
        assert main(args) == 0
    trace = json.loads(output.with_suffix('.mapping_trace.json').read_text())['entries']
    review = json.loads(output.with_suffix('.review.json').read_text())
    facts = json.loads(output.with_suffix('.facts.json').read_text())
    with_readback = []
    book = load_workbook(output)
    for entry in trace:
        if entry['field_key'] == 'support.other_materials':
            with_readback.append(json.loads(book[entry['sheet']][entry['cell']].value))
    book.close()
    return with_readback, review, facts



@pytest.mark.parametrize('mode', ['native', 'mixed', 'ocr'])
def test_public_native_relation(tmp_path, mode):
    payloads, review, facts = public_relation(tmp_path, 'Опора №7: крепление', mode=mode)
    assert payloads and payloads[0]['items'][0]['quantity'] == 2
    proofs = [p for f in facts['facts'] if f['field_key']=='support.other_materials' for p in f['provenance']]
    native = [p for p in proofs if p['method']=='direct_text']
    if mode != 'ocr':
        assert native and all(p['engine']=='PyMuPDF' for p in native)
        assert all(p['config']['native_block_index'] > 0 for p in native)
        assert all(p['config']['bbox_pt'] and p['config']['transform'] for p in native)

@pytest.mark.parametrize('description', ['Крепление на опорах №7, №8', 'Опора №99: крепление', 'Опора ВЛ', 'Тип опоры П11'])
def test_native_parent_guards(tmp_path, description):
    assert public_relation(tmp_path, description)[0] == []

def test_native_mismatched_quantity(tmp_path):
    def change(page, blocks):
        if page['page']==3: blocks[-1]['text']='3'
    assert public_relation(tmp_path, 'Опора №7: крепление', mutate=change)[0] == []

def test_native_misaligned(tmp_path):
    def change(page, blocks):
        blocks[-1]['bbox_px']=[590,170,600,180]
    assert public_relation(tmp_path, 'Опора №7: крепление', mutate=change)[0] == []

def test_native_single_page(tmp_path):
    def change(page, blocks):
        if page['page']==3: blocks[8]['text']='Без родителя'
    assert public_relation(tmp_path, 'Опора №7: крепление', mutate=change)[0] == []

@pytest.mark.parametrize('bad', [[0,0,0,10], [0,0,float('nan'),10], [0,0,float('inf'),10], [-1,0,10,10], [0,0,True,10]])
def test_source_view_rejects_invalid_geometry(bad):
    from ai36_pdf.material_source_view import material_source_spans
    page = {'render':{'dpi':150}, 'native_text':{'blocks':[{'text':'x','bbox_pt':bad}]},
            'ocr':{'blocks':[{'text':'y','bbox_px':bad}]}}
    assert material_source_spans(page, 'native_text') == {}
    assert material_source_spans(page, 'ocr') == {}


def test_source_view_keeps_namespaces_and_blank_indices():
    from ai36_pdf.material_source_view import material_source_spans
    page = {'render':{'dpi':144}, 'native_text':{'blocks':[
        {'text':'','bbox_pt':[0,0,1,1]}, {'text':'native','bbox_pt':[1,2,3,4]}]},
        'ocr':{'engine':'fixture','blocks':[{'text':'ocr','bbox_px':[10,20,30,40]}]}}
    native=material_source_spans(page,'native_text')
    ocr=material_source_spans(page,'ocr')
    assert native[1]['text']=='native' and native[1]['bbox_px']==[2,4,6,8]
    assert native[1]['config']['native_block_index']==1
    assert ocr[0]['text']=='ocr' and ocr[0]['config']['ocr_block_index']==0
    assert 'native_block_index' not in ocr[0]['config']
