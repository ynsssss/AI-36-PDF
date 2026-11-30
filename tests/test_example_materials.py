def test_example_dictionary_preserves_tokens_and_does_not_transfer_quantities():
    from ai36_pdf.example_materials import example_mapping
    match = example_mapping('пс-1-1')
    assert match['category'] == 'connection'
    assert all(e['workbook_sha256'] and e['cell'] and e['header_cell'] for e in match['evidence'])
    assert 'quantity' not in match
    assert example_mapping('ПС-1-10') is None
    assert example_mapping('ПС 1 1') is None
    assert example_mapping('PC-1-1') is None
    assert example_mapping('Зажим  плашечный ПС-1-1')['category'] == 'connection'


def test_ambiguous_example_mapping_is_not_promoted():
    from ai36_pdf.example_materials import example_mapping
    register = {'entries': [
        {'marks': ['A1'], 'category': 'supporting', 'evidence': {}},
        {'marks': ['A1'], 'category': 'tension', 'evidence': {}}]}
    assert example_mapping('A1', register=register) is None


def test_cached_foreign_decision_cannot_expand_rule_scope():
    from test_material_bindings import fixture
    from ai36_pdf.material_bindings import plan_material_bindings
    from ai36_pdf.mapping import map_structured_facts
    args=fixture()
    facts,bindings,_=plan_material_bindings(*args)
    facts['applied_customer_decisions']=[{'decision_id':'foreign-cached-rule',
        'scope':{'kind':'project-pdf','document_sha256':'b'*64},'applicable_pages':[1],
        'rules':[{'rule_id':'foreign-open','outcome':'open','field_key_prefixes':['material.']}]}]
    result=map_structured_facts(facts,args[4],bindings=bindings['bindings'],row_entities=bindings['row_entities'])
    assert {w['cell'] for w in result['writes']}=={'AH6','AI6'}


def test_exact_example_classifies_proven_parent_without_provider_artifact():
    import json
    from test_material_bindings import fixture
    from ai36_pdf.material_bindings import plan_material_bindings
    from ai36_pdf.mapping import map_structured_facts
    args = list(fixture())
    args[3]['plan_bound_materials'][0]['mark'] = 'ПС-1-1'
    payload = json.loads(args[1]['facts'][0]['normalized_value'])
    payload['items'][0]['mark_raw'] = 'ПС-1-1'
    args[1]['facts'][0]['normalized_value'] = json.dumps(payload)
    facts, bindings, review = plan_material_bindings(*args[:-1])
    mapped = map_structured_facts(facts, args[4], bindings=bindings['bindings'], row_entities=bindings['row_entities'])
    assert {w['cell']:w['value'] for w in mapped['writes']} == {'AL6':'ПС-1-1', 'AM6':2}
    assert review['material_resolution'][0]['classification_rule'] == 'materials.exact-example-mappings'
    # The dictionary must not borrow a parent fact for a differently written token.
    payload['items'][0]['mark_raw'] = 'ПС -1-1'
    args[1]['facts'][0]['normalized_value'] = json.dumps(payload)
    _, other_bindings, other_review = plan_material_bindings(*args[:-1])
    assert not other_bindings['bindings']
    assert other_review['material_resolution'][0]['status']=='parent_unresolved'
