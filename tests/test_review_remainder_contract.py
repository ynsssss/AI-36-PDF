"""R1: AV remainders are auditable schema-valid derived facts."""
import copy
import json
import pytest
from test_material_bindings import fixture
from ai36_pdf.material_bindings import plan_material_bindings, reconcile_other_materials
from ai36_pdf.mapping import map_structured_facts
from ai36_pdf.validation import require_valid


def prepared():
    args = list(fixture())
    payload = json.loads(args[1]['facts'][0]['normalized_value'])
    payload['items'].append({'mark_raw': 'UNKNOWN', 'quantity': None, 'unit': 'шт', 'status': 'quantity_conflict'})
    args[1]['facts'][0]['normalized_value'] = json.dumps(payload)
    facts, bindings, _ = plan_material_bindings(*args)
    mapped = map_structured_facts(facts, args[4], bindings=bindings['bindings'], row_entities=bindings['row_entities'])
    return facts, bindings, mapped


def test_retained_remainder_full_contract_and_idempotency():
    facts, bindings, mapped = prepared()
    original = copy.deepcopy(facts['facts'][0])
    assert reconcile_other_materials(facts, bindings, mapped)
    require_valid('structured_facts', facts)
    fact = facts['facts'][0]
    record = next(d for d in facts['derivations'] if d['derivation_id'] == fact['derivation_id'])
    assert record['formula_id'] == 'material.successfully_mapped_remainder.v1'
    assert record['output_value'] == fact['normalized_value']
    assert record['inputs']['source_payload'] == json.loads(original['normalized_value'])
    pairs = record['inputs']['successful_atomic_pairs']
    assert pairs
    for pair in pairs:
        for write in pair.values():
            assert write['fact_id'] and write['cell'] and write['sheet']
    for key in ('raw_value', 'provenance', 'candidates'):
        assert fact[key] == original[key]
    assert json.loads(fact['normalized_value'])['items'][0]['quantity'] is None
    snapshot = copy.deepcopy((facts, bindings))
    assert not reconcile_other_materials(facts, bindings, mapped)
    assert (facts, bindings) == snapshot


def test_derivations_bind_each_fact_parent_and_output():
    facts, bindings, mapped = prepared()
    other = copy.deepcopy(facts['facts'][0])
    other.update(fact_id=other['fact_id'] + ':other', entity_id='support:other')
    facts['facts'].append(other)
    entity = copy.deepcopy(facts['entities'][0])
    entity['entity_id'] = 'support:other'
    entity['evidence_fact_ids'] = [other['fact_id']]
    facts['entities'].append(entity)
    for write in list(mapped['writes']):
        duplicate = copy.deepcopy(write)
        duplicate['entity_id'] = 'support:other'
        mapped['writes'].append(duplicate)
    assert reconcile_other_materials(facts, bindings, mapped)
    require_valid('structured_facts', facts)
    ids = [f['derivation_id'] for f in facts['facts'] if f['field_key'] == 'support.other_materials']
    assert len(set(ids)) == 2
    first, _, first_mapped = prepared()
    first['facts'][0]['normalized_value'] = first['facts'][0]['normalized_value'].replace('UNKNOWN', 'OTHER')
    assert reconcile_other_materials(first, bindings, first_mapped)
    assert first['facts'][0]['derivation_id'] != ids[0]


def test_partial_pair_never_removes_material():
    facts, bindings, mapped = prepared()
    mapped['writes'] = mapped['writes'][:1]
    original = copy.deepcopy(facts)
    assert not reconcile_other_materials(facts, bindings, mapped)
    assert facts == original
    require_valid('structured_facts', facts)


@pytest.mark.parametrize('quantity,unit', [('2','шт.'),('3','шт'),('2','м')])
def test_public_conflict_and_dimensional_remainder_with_specialized_sibling(tmp_path, quantity, unit):
    from test_review_relation_regressions import public_relation
    payloads,review,facts=public_relation(tmp_path,'Опора №7: Поддерживающий зажим',quantity,
        prior=True,unit=unit,classified=True,sibling=True,dimensional_sibling=True)
    require_valid('structured_facts',facts)
    other={item['mark_raw']:item for payload in payloads for item in payload['items']}
    assert other['QZ-1']['quantity']==0.5 and other['QZ-1']['unit']=='м'
    assert 'PA1500' not in other
    qz=[e for e in review['engineering_dispositions'] if e['interpreted']['mark_raw']=='QZ-1']
    assert qz and all(e['terminal'] and e['disposition']=='written' and e['resolved_quantity']==0.5 for e in qz)
    if (quantity,unit)==('2','шт.'):
        assert 'ES1500' not in other
        assert not review.get('material_quantity_conflicts')
    else:
        assert other['ES1500']['quantity'] is None
        assert other['ES1500']['status']=='quantity_conflict'
    fact=next(f for f in facts['facts'] if f['field_key']=='support.other_materials')
    assert fact['status']=='derived'
    assert any(d['derivation_id']==fact['derivation_id'] and d['output_value']==fact['normalized_value']
               for d in facts['derivations'])


@pytest.mark.parametrize('quantity,unit', [('2', 'шт'), ('3', 'шт'), ('2', 'м')])
def test_public_mixed_material_export(tmp_path, quantity, unit):
    from test_review_relation_regressions import public_relation
    payloads, review, facts = public_relation(tmp_path, 'Опора №7: Поддерживающий зажим', quantity,
                                            prior=True, unit=unit, classified=True, sibling=True)
    require_valid('structured_facts', facts)
    from openpyxl import load_workbook
    trace = json.loads((tmp_path / 'filled.mapping_trace.json').read_text())['entries']
    book = load_workbook(tmp_path / 'filled.xlsx')
    material = [e for e in trace if e['field_key'].startswith('material.')]
    for entry in material:
        assert book[entry['sheet']][entry['cell']].value == entry['value']
    book.close()
    assert any(e['value'] == 'PA1500' for e in material)
    if (quantity, unit) == ('2', 'шт'):
        assert any(e['value'] == 'ES1500' for e in material)
    else:
        assert not any(e['value'] == 'ES1500' for e in material)
        es = [item for payload in payloads for item in payload['items'] if item['mark_raw'] == 'ES1500']
        assert es and all(item['quantity'] is None for item in es)
        assert any(e['disposition'] == 'quantity_conflict' and not e['terminal']
                   for e in review['engineering_dispositions'] if e['interpreted']['mark_raw'] == 'ES1500')
