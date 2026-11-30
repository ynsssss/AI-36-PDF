import json
from test_material_bindings import fixture
from ai36_pdf.material_bindings import plan_material_bindings
from ai36_pdf.mapping import map_structured_facts


def test_other_material_is_removed_only_after_successful_specialized_pair():
    from ai36_pdf.material_bindings import reconcile_other_materials
    args = list(fixture())
    # Include a second, unresolved material so the AV fact remains writable.
    payload = json.loads(args[1]['facts'][0]['normalized_value'])
    payload['items'].append({'mark_raw':'UNKNOWN','quantity':3,'unit':'шт'})
    args[1]['facts'][0]['normalized_value'] = json.dumps(payload)
    facts, bindings, _ = plan_material_bindings(*args)
    mapped = map_structured_facts(facts, args[4], bindings=bindings['bindings'], row_entities=bindings['row_entities'])
    assert reconcile_other_materials(facts, bindings, mapped)
    remaining = json.loads(next(f for f in facts['facts'] if f['field_key']=='support.other_materials')['normalized_value'])
    assert [item['mark_raw'] for item in remaining['items']] == ['UNKNOWN']
    assert not reconcile_other_materials(facts, bindings, mapped)


def test_other_material_is_preserved_when_mapper_rejects_pair():
    from ai36_pdf.material_bindings import reconcile_other_materials
    args = fixture()
    facts, bindings, _ = plan_material_bindings(*args)
    assert not reconcile_other_materials(facts, bindings, {'writes':[]})
    assert json.loads(facts['facts'][0]['normalized_value'])['items'][0]['mark_raw'] == 'A1'
