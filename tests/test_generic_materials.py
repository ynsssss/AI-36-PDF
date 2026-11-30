def test_unverified_generic_diagram_proximity_cannot_create_asset_facts():
    from ai36_pdf.generic_materials import add_plan_materials
    from ai36_pdf.contracts import build_extracted_document
    doc=build_extracted_document(path='unverified.pdf',sha256='b'*64,page_count=2,pages=[
        {'page':p,'ocr':{'status':'success','engine':'fixture','blocks':[
            {'text':'№1 П11','bbox_px':[0,0,100,20]},
            {'text':'ES1500-2','bbox_px':[20,30,60,50]}]},'render':{'dpi':150}} for p in (1,2)])
    items=[{'page':p,'block_indices':[1,0],'status':'readable','item_kind':'plan_callout',
            'parent_reference':'support:plan:1','mark_raw':'ES1500','quantity_raw':'2'} for p in (1,2)]
    facts={'facts':[]}; bindings={'bindings':[],'row_entities':{'S':{'6':'support:bbbbbbbbbbbb:local:1'}}}
    review={'sheet':'S','plan_bound_materials':[]}
    profile={'sheets':{'S':{'header_paths':{'AV':'Прочее'},'allowed_write_cells':['AV6']}}}
    add_plan_materials(doc,facts,bindings,review,profile,items)
    assert not facts['facts'] and not bindings['bindings']
    assert review['unverified_plan_materials']


def test_generic_plan_material_bridge_requires_existing_confirmed_parent_and_consensus(tmp_path, monkeypatch):
    import hashlib
    from ai36_pdf import generic_materials
    from ai36_pdf.generic_materials import add_plan_materials
    from ai36_pdf.contracts import build_extracted_document
    doc = build_extracted_document(path='test.pdf', sha256='a'*64, page_count=2, pages=[
        {'page': p, 'ocr': {'status':'success','engine':'fixture','blocks':[
            {'text':'№1 П11','bbox_px':[0,0,100,20]},
            {'text':'ES1500-2','bbox_px':[20,30,60,50]}]}, 'render': {'dpi':150}}
        for p in (1,2)])
    items = [{'page': p, 'block_indices':[1,0], 'status':'readable',
              'item_kind':'plan_callout', 'parent_reference':'support:plan:1',
              'mark_raw':'ES1500', 'quantity_raw':'2'} for p in (1,2)]
    # A test-only saved verification register is distinct from an OCR proximity candidate.
    from PIL import Image
    source_pdf=tmp_path/'synthetic.pdf'; source_pdf.write_bytes(b'synthetic source identity only')
    digest=hashlib.sha256(source_pdf.read_bytes()).hexdigest()
    doc['document'].update(path=str(source_pdf),sha256=digest)
    render=tmp_path/'fixture.png'; Image.new('RGB',(120,80),'white').save(render)
    crop=tmp_path/'crop.png'; Image.open(render).crop((0,0,110,60)).save(crop)
    records=[]
    for page in doc['pages']:
        page['render']['path']=str(render)
        records.append({'document_sha256':digest,'page':page['page'],
            'crop_path':str(crop),'crop_bbox_px':[0,0,110,60],
            'crop_sha256':hashlib.sha256(crop.read_bytes()).hexdigest(),
            'parent_reference':'support:plan:1','mark_raw':'ES1500','quantity_raw':'2','unit':'шт',
            'verification':'visual_review','reviewer':'test-fixture', 'dpi':150,
            'render_sha256':hashlib.sha256(render.read_bytes()).hexdigest(),
            'evidence':[{'text':page['ocr']['blocks'][index]['text'],
                         'bbox_px':page['ocr']['blocks'][index]['bbox_px']} for index in (1,0)]})
    monkeypatch.setattr(generic_materials,'load_supplemental_policy',lambda name:{'verified_plan_bindings':records})
    facts = {'facts':[]}
    bindings = {'bindings':[], 'row_entities':{'ВЛ-0,4кВ':{'6':'support:'+digest[:12]+':local:1'}}}
    review = {'sheet':'ВЛ-0,4кВ','plan_bound_materials':[]}
    profile = {'sheets':{'ВЛ-0,4кВ':{'header_paths':{'AV':'Прочее'},'allowed_write_cells':['AV6']}}}
    add_plan_materials(doc, facts, bindings, review, profile, items)
    assert review['plan_bound_materials'][0]['entity_id'] == 'support:'+digest[:12]+':local:1'
    assert review['plan_bound_materials'][0]['quantity'] == 2
    assert facts['facts'][0]['status'] == 'present'
    assert bindings['bindings'][0]['cell'] == 'AV6'
    # A reviewed parent is not created merely because a material mentions it.
    other = {'facts':[]}; no_parent = {'bindings':[], 'row_entities':{'ВЛ-0,4кВ':{}}}
    add_plan_materials(doc, other, no_parent, {'sheet':'ВЛ-0,4кВ','plan_bound_materials':[]}, profile, items)
    assert not other['facts'] and not no_parent['bindings']
    from ai36_pdf.completion import write_review_workbook
    review.update(questions=[], rows=[{'row':6,'entity_id':'support:'+digest[:12]+':local:1','description':'test support'}],
                  cell_coverage=[], unbound_materials=[])
    write_review_workbook(tmp_path/'generic-review.xlsx',review)
