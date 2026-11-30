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


def public_relation(tmp_path, description, quantity='2', *, prior=False, unit=None, classified=False, sibling=False, dimensional_sibling=False):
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


@pytest.mark.parametrize('description', ['Крепление на опорах №7, №8', 'Крепление на опоре №7–9',
                                         'Крепление на опоре №7 и 8', 'Опора №7, опора №8'])
def test_public_multiple_parents_do_not_allocate_to_first(tmp_path, description):
    payloads,review,_ = public_relation(tmp_path, description)
    assert payloads == []
    assert not any(e['terminal'] and e['disposition']=='written' for e in review['engineering_dispositions'])


def test_public_single_parent_control(tmp_path):
    payloads,_,_ = public_relation(tmp_path, 'Опора №7: крепление')
    assert payloads[0]['items'][0]['quantity'] == 2
    assert payloads[0]['items'][0]['unit'] == 'м'


def test_public_fractional_positive_quantity(tmp_path):
    payloads,_,_ = public_relation(tmp_path,'Опора №7: крепление','0,5')
    assert payloads[0]['items'][0]['quantity'] == 0.5
    assert payloads[0]['items'][0]['unit'] == 'м'


@pytest.mark.parametrize('quantity', ['0', '0,0', '-0,5', '2/4,0'])
def test_public_nonpositive_or_compound_quantity_is_not_scalar(tmp_path, quantity):
    payloads,_,_ = public_relation(tmp_path, 'Опора №7: крепление', quantity)
    assert payloads == []


@pytest.mark.parametrize('label', ['№7', 'N°7', 'No7', 'Nº7', 'N7'])
def test_single_support_label_grammar_keeps_one_identity(label):
    from ai36_pdf.narrative_equipment import single_support_label
    assert single_support_label('Крепление на опоре '+label+': QZ-1') == '7'
    assert single_support_label('Крепление на опоре '+label+'–9') is None


@pytest.mark.parametrize('parent', ['на опорах №7, №8', 'на опоре №7–9', 'на опоре №7 и 8'])
def test_narrative_does_not_reuse_a_list_prefix(parent):
    from ai36_pdf.narrative_equipment import extract_narrative_equipment
    item = extract_narrative_equipment({'pages':[{'page':1,'ocr':{'status':'success','blocks':[
        _block('Монтаж щита учета НКУ-ЩУ-3-4 470х300х180 мм 2ВА100А IP54 '+parent,0,0,800)]}}]})['items'][0]
    assert item['parent_reference'] is None


def test_public_prior_plan_and_table_agreement_keeps_one_item(tmp_path):
    payloads,review,_ = public_relation(tmp_path,'Опора №7: крепление','2',prior=True)
    assert len(payloads) == 1
    assert len(payloads[0]['items']) == 1
    assert payloads[0]['items'][0]['quantity'] == 2
    assert not review.get('material_quantity_conflicts')


@pytest.mark.parametrize('quantity,unit', [('3','шт'),('2','м')])
def test_public_prior_plan_conflict_is_not_written_as_confirmed(tmp_path, quantity, unit):
    payloads,review,facts = public_relation(tmp_path,'Опора №7: крепление',quantity,prior=True,unit=unit)
    assert not any(item.get('mark_raw')=='ES1500' and item.get('quantity') is not None
                   and item.get('status') in {None,'resolved','confirmed'}
                   for payload in payloads for item in payload['items'])
    assert any(i.get('reason_code')=='quantity_conflict' for i in review['review_items'])
    conflict_entries = [e for e in review['engineering_dispositions']
                        if e['interpreted']['mark_raw']=='ES1500']
    assert conflict_entries and all(e['disposition']=='quantity_conflict' and not e['terminal'] for e in conflict_entries)
    assert any('3' in str(r) or 'м' in str(r) for r in review.get('material_relations',[]))
    assert facts['facts']
