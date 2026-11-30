"""Synthetic relation contracts; not real-project evidence."""
import json
from ai36_pdf.generic_materials import add_text_table_materials
from ai36_pdf.contracts import build_extracted_document


def fixture():
    blocks = [{'text':t, 'bbox_px':b} for t,b in [
        ('Опора №7: крепление', [0,20,180,40]), ('QZ-1',[190,20,240,40]),
        ('м',[250,20,270,40]), ('2',[280,20,300,40])]]
    doc = build_extracted_document(path='synthetic.pdf', sha256='a'*64, page_count=1,
        pages=[{'page':1,'ocr':{'status':'success','engine':'fixture','blocks':blocks},'render':{'dpi':150}}])
    row = {'page':1,'block_indices':[0,1,2,3], 'description_raw':blocks[0]['text'],
           'mark_raw':'QZ-1','quantity_raw':'2','unit_raw':'м','status':'readable',
           'scope':'equipment','item_kind':'specification_row'}
    entity='support:aaaaaaaaaaaa:local:7'
    facts={'facts':[]}; bindings={'bindings':[],'row_entities':{'S':{'6':entity}}}
    review={'sheet':'S','plan_bound_materials':[],'logical_engineering_rows':[row]}
    profile={'sheets':{'S':{'header_paths':{'AV':'Прочее'},'allowed_write_cells':['AV6']}}}
    return doc,facts,bindings,review,profile


def test_explicit_same_row_relation_preserves_nonpiece_unit(tmp_path):
    args=fixture()
    import copy
    args[0]['pages'].append({**copy.deepcopy(args[0]['pages'][0]), 'page':2})
    args[0]['document']['page_count']=2
    args[3]['logical_engineering_rows'].append({**args[3]['logical_engineering_rows'][0], 'page':2})
    add_text_table_materials(*args)
    payload=json.loads(args[1]['facts'][0]['normalized_value'])
    assert payload['items'][0]['quantity']==2
    assert payload['items'][0]['unit']=='м'
    assert args[2]['bindings'][0]['cell']=='AV6'
    assert args[3]['material_relations'][0]['relation_type']=='explicit_table_parent'
    from pathlib import Path
    from ai36_pdf.structured_facts import build_structured_facts
    from ai36_pdf.mapping import map_structured_facts
    from ai36_pdf.template import export_workbook
    from openpyxl import load_workbook
    root=Path(__file__).resolve().parents[1]
    profile=json.loads((root/'artifacts/templates/canonical_template_profile.v7.json').read_text())
    facts=build_structured_facts(args[0],[]);facts['facts']=args[1]['facts']
    sheet='ВЛ-0,4кВ'
    bindings=args[2]
    bindings['row_entities'][sheet]=bindings['row_entities'].pop('S')
    for binding in bindings['bindings']:
        binding['sheet']=sheet
    mapped=map_structured_facts(facts,profile,bindings=bindings['bindings'],row_entities=bindings['row_entities'])
    assert len(mapped['writes'])==1
    output=tmp_path/'explicit-table.xlsx'
    export_workbook(root/'artifacts/templates/canonical_blank.v7.xlsx',output,profile,writes=mapped['writes'])
    assert json.loads(load_workbook(output)[sheet]['AV6'].value)['items'][0]['unit']=='м'


def test_neighbor_row_cannot_supply_parent():
    args=fixture();args[3]['logical_engineering_rows'][0]['description_raw']='Крепление'
    add_text_table_materials(*args)
    assert not args[1]['facts']


def test_narrative_join_reaches_registered_mapper_and_xlsx(tmp_path):
    from pathlib import Path
    from ai36_pdf.structured_facts import build_structured_facts
    from ai36_pdf.mapping import map_structured_facts
    from ai36_pdf.template import export_workbook
    from openpyxl import load_workbook
    root=Path(__file__).resolve().parents[1]
    mark='НКУ-ЩУ-3-4 470х300х180 мм 2ВА 100А IP54'
    doc=build_extracted_document(path='synthetic.pdf',sha256='b'*64,page_count=2,pages=[
        {'page':1,'ocr':{'status':'success','engine':'fixture','blocks':[
            {'text':'Монтаж щита учета '+mark+' на опоре №7', 'bbox_px':[10,10,900,30]}]},'render':{'dpi':150}},
        {'page':2,'ocr':{'status':'success','engine':'fixture','blocks':[
            {'text':'Монтаж шкафа '+mark,'bbox_px':[10,10,700,30]},
            {'text':'1','bbox_px':[710,10,730,30]},
            {'text':'шт','bbox_px':[740,10,770,30]}]},'render':{'dpi':150}}])
    facts=build_structured_facts(doc,[])
    entity='support:bbbbbbbbbbbb:local:7';sheet='ВЛ-0,4кВ'
    bindings={'bindings':[],'row_entities':{sheet:{'6':entity}}}
    row={'page':2,'block_indices':[0,1,2], 'description_raw':'Монтаж шкафа '+mark,
         'quantity_raw':'1','unit_raw':'шт','status':'readable','item_kind':'work_row'}
    review={'sheet':sheet,'plan_bound_materials':[],'logical_engineering_rows':[row]}
    profile=json.loads((root/'artifacts/templates/canonical_template_profile.v7.json').read_text())
    add_text_table_materials(doc,facts,bindings,review,profile)
    mapped=map_structured_facts(facts,profile,bindings=bindings['bindings'],row_entities=bindings['row_entities'])
    assert len(mapped['writes'])==1
    output=tmp_path/'relation.xlsx'
    export_workbook(root/'artifacts/templates/canonical_blank.v7.xlsx',output,profile,writes=mapped['writes'])
    payload=json.loads(load_workbook(output)[sheet]['AV6'].value)
    assert payload['items'][0]['quantity']==1
    assert payload['items'][0]['mark_raw']==mark
    # Different protection variant cannot lend its installation quantity.
    row['description_raw']=row['description_raw'].replace('IP54','IP55')
    fresh=build_structured_facts(doc,[])
    add_text_table_materials(doc,fresh,{'bindings':[],'row_entities':bindings['row_entities']},review,profile)
    assert not fresh['facts']


def test_unconfirmed_parent_and_conflicting_counts_not_allocated():
    for change in ('parent','count'):
        args=fixture()
        if change=='parent':args[2]['row_entities']['S']={}
        else:
            import copy
            page=copy.deepcopy(args[0]['pages'][0]);page['page']=2
            page['ocr']['blocks'][3]['text']='3'
            args[0]['pages'].append(page)
            row=dict(args[3]['logical_engineering_rows'][0],page=2,quantity_raw='3')
            args[3]['logical_engineering_rows'].append(row)
        add_text_table_materials(*args)
        assert not args[1]['facts']
