"""Closure regressions for unit/count contracts through actual public completion."""
import json

import pytest

from test_review_relation_regressions import public_relation


def material_trace(tmp_path):
    return [e for e in json.loads((tmp_path/'filled.mapping_trace.json').read_text())['entries']
            if e['field_key'].startswith('material.')]


@pytest.mark.parametrize('unit', ['шт','шт.'])
def test_public_fractional_piece_count_is_not_confirmed(tmp_path, unit):
    payloads,review,_ = public_relation(tmp_path,'Опора №7: Поддерживающий зажим',
                                      '0,5',unit=unit,classified=True)
    assert material_trace(tmp_path) == []
    assert not any(i.get('quantity')==0.5 and i.get('status') in {None,'resolved','confirmed'}
                   for payload in payloads for i in payload['items'])
    assert not any(e['terminal'] and e['interpreted']['mark_raw']=='QZ-1'
                   for e in review['engineering_dispositions'])


def test_public_fractional_metres_are_preserved_after_classification(tmp_path):
    payloads,review,_ = public_relation(tmp_path,'Опора №7: Поддерживающий зажим',
                                      '0,5',unit='м',classified=True)
    assert material_trace(tmp_path) == []
    assert payloads[0]['items'][0]['quantity'] == 0.5
    assert payloads[0]['items'][0]['unit'] == 'м'
    assert all(e['disposition']=='written' for e in review['engineering_dispositions'])


@pytest.mark.parametrize('unit', ['шт','шт.'])
def test_public_piece_unit_spellings_agree_with_verified_plan(tmp_path, unit):
    payloads,review,_ = public_relation(tmp_path,'Опора №7: Поддерживающий зажим',
                                      '2',unit=unit,prior=True,classified=True)
    assert not review.get('material_quantity_conflicts')
    writes = material_trace(tmp_path)
    assert {w['cell']:w['value'] for w in writes} == {'AH5':'ES1500','AI5':2}
    assert payloads == []
    # Retain the table's literal unit even when its comparison form is equivalent.
    assert all(r['unit']==unit for r in review['material_relations'])


def test_fractional_piece_av_is_not_reported_complete():
    from test_review_resolved_disposition import _synthetic_inputs
    from ai36_pdf.engineering_items import engineering_dispositions
    from ai36_pdf.cell_coverage import explain_cell_coverage
    facts,review,mapped = _synthetic_inputs()
    fact=facts['facts'][0]
    payload=json.loads(fact['normalized_value'])
    payload['items'][0]['quantity']=0.5
    fact['normalized_value']=json.dumps(payload)
    source=review['engineering_items'][0]
    source['quantity_raw']='0,5'
    source['unit_raw']='шт'
    review.update(sheet='S',rows=[{'row':7,'entity_id':source['parent_reference']}])
    coverage=explain_cell_coverage(facts,{'row_entities':{'S':{'7':source['parent_reference']}}},
        review,{'sheets':{'S':{'header_paths':{'AV':'Прочее'}}}},mapped)
    assert coverage[0]['resolution_status']=='unresolved'
    row, = engineering_dispositions(facts,review,mapped)
    assert not row['terminal']
    assert row['resolved_quantity'] is None


def test_specialized_mapper_rejects_fractional_count_atomically():
    from test_material_bindings import fixture
    from ai36_pdf.material_bindings import plan_material_bindings
    from ai36_pdf.mapping import map_structured_facts
    args=fixture()
    facts,bindings,_ = plan_material_bindings(*args)
    quantity=next(f for f in facts['facts'] if f['field_key']=='material.supporting.1.quantity')
    quantity['normalized_value']=0.5
    mapped=map_structured_facts(facts,args[4],bindings=bindings['bindings'],row_entities=bindings['row_entities'])
    assert not any(w['field_key'].startswith('material.') for w in mapped['writes'])
    assert any(i['code']=='INVALID_MATERIAL_PIECE_COUNT' for i in mapped['review_issues'])
