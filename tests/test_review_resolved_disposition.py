"""Read-only disposition regressions; saved deliveries are not golden workbooks."""
import copy
import json
import os
from pathlib import Path

import pytest

from ai36_pdf.engineering_items import engineering_dispositions


HAVAN_DELIVERY = Path(os.environ.get(
    'AI36_HAVAN_VERIFIED_DELIVERY',
    '/Users/sanzensekai/Documents/AI-36-PDF/artifacts/deliveries/'
    'agent_correction.v1/verified.v2/havan',
))
CABINET_SOURCE_ID = '3662b36125897724a5ab5de4'


def test_saved_havan_resolved_cabinet_keeps_raw_unknown_without_open_quantity_issue():
    paths = [HAVAN_DELIVERY / f'filled.{kind}.json'
             for kind in ('facts', 'review', 'mapping_trace')]
    if not all(path.is_file() for path in paths):
        pytest.skip('Set AI36_HAVAN_VERIFIED_DELIVERY to the saved verified.v2 Havan delivery')
    facts, review, trace = [json.loads(path.read_text(encoding='utf-8')) for path in paths]
    # The persisted mapping trace records physical writes, not a fresh export.
    mapped = {'writes': trace['entries'], 'review_issues': facts.get('review_issues', [])}
    original = json.dumps([facts, review, mapped], sort_keys=True, ensure_ascii=False)
    saved = next(row for row in review['engineering_dispositions']
                 if row['source_item_id'] == CABINET_SOURCE_ID)
    assert saved['disposition'] == 'quantity_unresolved'  # Reviewer finding, not desired output.
    assert saved['interpreted']['quantity_raw'] is None
    fact = next(fact for fact in facts['facts']
                if fact['fact_id'] == 'support.other_materials:support:plan:2')
    payload = json.loads(fact['normalized_value'])
    index, cabinet = next((index, item) for index, item in enumerate(payload['items'])
                          if item['mark_raw'] == saved['interpreted']['mark_raw'])
    assert fact['status'] == 'present'
    assert fact['resolution']['status'] == 'selected'
    assert payload['parent_entity_id'] == saved['parent_entity_id'] == 'support:plan:2'
    assert cabinet['status'] == 'resolved'
    assert (cabinet['quantity'], cabinet['unit'], cabinet['source_pages']) == (1, 'шт', [13, 28])
    assert {p['page'] for p in fact['provenance']} == {13, 28, 29, 31}

    result = engineering_dispositions(facts, review, mapped)
    row = next(row for row in result if row['source_item_id'] == CABINET_SOURCE_ID)

    assert row['disposition'] == 'written'
    assert row['applicability'] == 'written'
    assert row['terminal'] is True
    assert row['required_evidence'] is None
    assert row['next_action'] is None
    assert row['physical_writes'] == [{'sheet': 'ВЛ-0,4кВ', 'cell': 'AV7'}]
    assert row['interpreted']['quantity_raw'] is None
    assert row['interpreted']['unit_raw'] is None
    assert row['resolved_quantity'] == 1
    assert row['resolved_unit'] == 'шт'
    assert row['resolved_quantity_evidence'] == [{
        'fact_id': fact['fact_id'], 'item_index': index, 'source_pages': [13, 28],
        'evidence_refs': [p for p in fact['provenance'] if p['page'] in (13, 28)],
    }]
    assert json.dumps([facts, review, mapped], sort_keys=True, ensure_ascii=False) == original


def _synthetic_inputs():
    digest = 'a' * 64
    parent = 'support:plan:2'
    fact_id = 'support.other_materials:' + parent
    source = {
        'page': 13, 'block_indices': [16, 17], 'bbox_px': [1, 2, 3, 4],
        'item_kind': 'narrative_equipment', 'scope': 'equipment',
        'mark_raw': 'CABINET-A', 'parent_reference': parent,
        'quantity_raw': None, 'unit_raw': None,
        'status': 'parent_confirmed_quantity_unknown',
    }
    item = {'mark_raw': 'CABINET-A', 'quantity': 1, 'unit': 'шт',
            'status': 'resolved', 'source_pages': [13, 28]}
    payload = {'parent_entity_id': parent, 'items': [item]}
    fact = {
        'fact_id': fact_id, 'entity_id': parent, 'field_key': 'support.other_materials',
        'status': 'present', 'resolution': {'status': 'selected'},
        'normalized_value': json.dumps(payload),
        'provenance': [{'document_sha256': digest, 'page': page} for page in (13, 28)],
    }
    return (
        {'document': {'sha256': digest}, 'facts': [fact]},
        {'engineering_items': [source], 'cell_coverage': [{
            'fact_id': fact_id, 'status': 'written', 'resolution_status': 'complete',
            'unresolved_item_indices': [],
        }]},
        {'writes': [{'fact_id': fact_id, 'sheet': 'S', 'cell': 'AV7'}], 'review_issues': []},
    )


@pytest.mark.parametrize(('target', 'updates'), [
    ('item', {'quantity': None}),
    ('item', {'quantity': 'not-a-number'}),
    ('item', {'quantity': True}),
    ('item', {'unit': None}),
    ('item', {'unit': ' '}),
    ('item', {'status': 'quantity_review_required'}),
    ('item', {'status': 'wrong'}),
    ('item', {'status': None}),
    ('item', {'source_pages': [28]}),
    ('item', {'source_pages': None}),
    ('item', {'mark_raw': 'CABINET-A1'}),
    ('payload', {'parent_entity_id': 'support:plan:3'}),
    ('fact', {'entity_id': 'support:plan:3'}),
    ('fact', {'status': 'conflict'}),
    ('fact', {'resolution': {'status': 'unresolved'}}),
    ('fact', {'provenance': [{'document_sha256': 'b' * 64, 'page': 13}]}),
    ('fact', {'provenance': [{'document_sha256': 'a' * 64, 'page': 28}]}),
])
def test_invalid_or_unrelated_selected_item_cannot_resolve_raw_unknown(target, updates):
    facts, review, mapped = _synthetic_inputs()
    fact = facts['facts'][0]
    payload = json.loads(fact['normalized_value'])
    {'fact': fact, 'payload': payload, 'item': payload['items'][0]}[target].update(updates)
    fact['normalized_value'] = json.dumps(payload)

    row, = engineering_dispositions(facts, review, mapped)

    assert row['resolved_quantity'] is None
    assert row['resolved_unit'] is None
    assert row['resolved_quantity_evidence'] == []
    assert row['interpreted']['quantity_raw'] is None
    assert row['disposition'] in {'quantity_unresolved', 'written_quantity_unresolved'}
    assert row['terminal'] is False
    assert row['required_evidence']


@pytest.mark.parametrize('raw_quantity', [None, '1'])
@pytest.mark.parametrize('updates', [
    {'quantity': None}, {'status': 'quantity_review_required'}, {'unit': None},
])
def test_unresolved_nested_item_is_not_closed_by_raw_quantity_or_complete_cell_coverage(
        raw_quantity, updates):
    facts, review, mapped = _synthetic_inputs()
    fact = facts['facts'][0]
    payload = json.loads(fact['normalized_value'])
    payload['items'][0].update(updates)
    fact['normalized_value'] = json.dumps(payload)
    review['engineering_items'][0]['quantity_raw'] = raw_quantity

    row, = engineering_dispositions(facts, review, mapped)

    assert row['disposition'] == 'written_quantity_unresolved'
    assert row['terminal'] is False
    assert row['physical_writes'] == [{'sheet': 'S', 'cell': 'AV7'}]
    assert row['resolved_quantity'] is None
    assert row['interpreted']['quantity_raw'] == raw_quantity


def test_mixed_av_write_resolves_cabinet_without_closing_its_unresolved_sibling():
    facts, review, mapped = _synthetic_inputs()
    fact = facts['facts'][0]
    payload = json.loads(fact['normalized_value'])
    payload['items'].append({
        'mark_raw': 'CABINET-B', 'quantity': None, 'unit': 'шт',
        'status': 'quantity_review_required', 'source_pages': [13],
    })
    fact['normalized_value'] = json.dumps(payload)
    sibling = copy.deepcopy(review['engineering_items'][0])
    sibling.update(mark_raw='CABINET-B', block_indices=[18, 19])
    review['engineering_items'].append(sibling)
    review['cell_coverage'][0].update(resolution_status='partial', unresolved_item_indices=[1])

    result = engineering_dispositions(facts, review, mapped)
    by_mark = {row['interpreted']['mark_raw']: row for row in result}
    cabinet, unresolved = by_mark['CABINET-A'], by_mark['CABINET-B']

    assert cabinet['disposition'] == 'written'
    assert cabinet['terminal'] is True
    assert cabinet['resolved_quantity'] == 1
    assert cabinet['resolved_unit'] == 'шт'
    assert cabinet['resolved_quantity_evidence'][0]['item_index'] == 0
    assert unresolved['disposition'] == 'written_quantity_unresolved'
    assert unresolved['terminal'] is False
    assert unresolved['resolved_quantity'] is None
    assert cabinet['physical_writes'] == unresolved['physical_writes'] == [
        {'sheet': 'S', 'cell': 'AV7'}]


@pytest.mark.parametrize(('target', 'updates'), [
    ('item', {'source_pages': [28]}),
    ('payload', {'parent_entity_id': 'support:plan:3'}),
    ('fact', {'status': 'conflict'}),
    ('fact', {'resolution': {'status': 'unresolved'}}),
])
def test_partial_av_cannot_close_raw_numeric_without_a_trusted_item_resolution(target, updates):
    facts, review, mapped = _synthetic_inputs()
    fact = facts['facts'][0]
    payload = json.loads(fact['normalized_value'])
    {'fact': fact, 'payload': payload, 'item': payload['items'][0]}[target].update(updates)
    fact['normalized_value'] = json.dumps(payload)
    review['engineering_items'][0]['quantity_raw'] = '1'
    review['cell_coverage'][0].update(resolution_status='partial', unresolved_item_indices=[0])

    row, = engineering_dispositions(facts, review, mapped)

    assert row['resolved_quantity'] is None
    assert row['disposition'] == 'written_quantity_unresolved'
    assert row['terminal'] is False


def test_mapper_reconciled_remainder_keeps_selected_item_resolution():
    facts, review, mapped = _synthetic_inputs()
    fact = facts['facts'][0]
    fact.update(status='derived', derivation_id='material.successfully_mapped_remainder.v1:test')
    facts['derivations']=[{'derivation_id':fact['derivation_id'],
        'formula_id':'material.successfully_mapped_remainder.v1',
        'inputs':{'fact_id':fact['fact_id']},'output_value':fact['normalized_value']}]
    row, = engineering_dispositions(facts, review, mapped)
    assert row['disposition'] == 'written'
    assert row['resolved_quantity'] == 1
    assert row['interpreted']['quantity_raw'] is None


@pytest.mark.parametrize('conflict_origin', ['source', 'material_resolution'])
def test_explicit_quantity_conflict_has_priority_over_partial_av_coverage(conflict_origin):
    facts, review, mapped = _synthetic_inputs()
    source = review['engineering_items'][0]
    if conflict_origin == 'source':
        source['status'] = 'conflicting_evidence'
    else:
        review['material_resolution'] = [{
            'parent_entity_id': source['parent_reference'], 'mark': source['mark_raw'],
            'status': 'source_conflict',
        }]
    fact = facts['facts'][0]
    payload = json.loads(fact['normalized_value'])
    payload['items'][0].update(
        status='quantity_conflict', quantity=None, unit=None,
        quantity_alternatives=[{'quantity': 1, 'source_pages': [28]},
                               {'quantity': 2, 'source_pages': [32]}])
    fact['normalized_value'] = json.dumps(payload)
    review['cell_coverage'][0].update(resolution_status='partial', unresolved_item_indices=[0])
    original = copy.deepcopy((facts, review, mapped))

    row, = engineering_dispositions(facts, review, mapped)

    assert row['disposition'] == 'quantity_conflict'
    assert row['applicability'] == 'quantity_conflict'
    assert row['owner'] == 'engineer'
    assert row['terminal'] is False
    assert row['resolved_quantity'] is None
    assert row['resolved_unit'] is None
    assert row['physical_writes'] == [{'sheet': 'S', 'cell': 'AV7'}]
    assert (facts, review, mapped) == original
