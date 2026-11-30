import json
from test_material_bindings import fixture
from ai36_pdf.material_bindings import plan_material_bindings


def test_piece_slots_do_not_drop_metre_unit():
    args=fixture()
    args[3]['plan_bound_materials'][0]['unit']='м'
    value=json.loads(args[1]['facts'][0]['normalized_value'])
    value['items'][0]['unit']='м'
    args[1]['facts'][0]['normalized_value']=json.dumps(value)
    facts,bindings,review=plan_material_bindings(*args)
    assert not bindings['bindings']
    assert review['material_resolution'][0]['status']=='unit_not_supported_by_slot'
    assert json.loads(facts['facts'][0]['normalized_value'])['items'][0]['unit']=='м'
