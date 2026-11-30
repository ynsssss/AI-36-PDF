"""Independent counterexamples for the repeated-equipment contract.

These tests describe the ownership contract independently of a particular
implementation.  They build a one-page synthetic document, its already
resolved facts/bindings/review and an offline ``replay`` semantic artifact,
then call only the public ``apply_semantic_mapping`` entry point.

Covered counterexamples:

* A1/B2 — a mark for one cabinet and a count for another cabinet in the same
  proof fragment must not become one ``A1 / 7`` object, and separating them
  must not silently discard the confirmed mark;
* permutation — the result must not depend on proposal order;
* missing link — a mark and a count from different sources with no proven
  installation-id link must stay separate;
* repeated/related sources — one cabinet named in several related blocks is
  one physical object, not several;
* local field failure — one invalid proposal is quarantined and does not
  cancel the valid independent proposals;
* parents without rows — a proven parent that has no workbook row still owns
  its equipment, and the missing placement is reported instead of silently
  re-parenting the object.

Run against any tree:

    PYTHONPATH=<tree>/src python -m pytest -q tests/test_repeat_equipment_contract.py
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from ai36_pdf.contracts import Candidate, FactGroup, Provenance
from ai36_pdf.llm_batch import _digest
from ai36_pdf.semantic_mapping import PROMPT_VERSION, apply_semantic_mapping
from ai36_pdf.structured_facts import _fact_from_group

ROOT = Path(__file__).resolve().parents[1]
SHA = 'e' * 64
SHEET = 'ВЛ-0,4кВ'


def _profile():
    path = ROOT / 'artifacts/templates/canonical_template_profile.v7.json'
    assert path.is_file(), f'profile fixture is missing: {path}'
    return json.loads(path.read_text())


def _fact(field_key, entity_id, value, block_index=0):
    provenance = Provenance(
        SHA, 1, (10, 10, 400, 30), 'direct_text', 'PyMuPDF',
        {'evidence_id': f'p1:native_text:{block_index}'}, 200)
    candidate = Candidate(value, value, None, 'text', 'native_text',
                          (provenance,), None, None, ())
    group = FactGroup(field_key, entity_id, (candidate,), 'selected',
                      rule_id='repeat-equipment-contract-fixture',
                      selected_candidate_index=0)
    return _fact_from_group(group)


def _equipment(field_key, label, raw, normalized, unit, normalization, block,
               parent='№1'):
    return {
        'entity_type': 'equipment', 'entity_label': label,
        'field_key': field_key, 'raw_value': raw, 'normalized_value': normalized,
        'unit': unit, 'evidence_refs': [f'p1:native_text:{block}'],
        'source_page': 1, 'normalization': normalization,
        'rationale': 'Строка источника называет установку и значение.',
        'parent_entity_label': parent,
    }


def _build(blocks, items, *, supports=('№1',), support_rows=(9,),
           parent_proof=True, occupied=(), extra_facts=()):
    """Return the public-entry-point arguments for a synthetic page.

    ``support_rows`` is aligned with ``supports``; ``None`` means the proven
    parent exists in the fact table but has no workbook row.  ``occupied``
    rows are unrelated rows that make a sheet technically full.
    """
    document = {'path': 'repeat-equipment-contract.pdf', 'sha256': SHA,
                'page_count': 1}
    native_blocks = [
        {'text': text, 'bbox_pt': [10, 10 + 30 * index, 500, 30 + 30 * index]}
        for index, text in enumerate(blocks)]
    extracted = {
        'document': document,
        'pages': [{'page': 1, 'render': {'dpi': 200},
                   'native_text': {'status': 'usable', 'blocks': native_blocks},
                   'ocr': {'status': 'skipped', 'blocks': []}}],
    }
    entities = [
        {'entity_id': 'project:1', 'entity_type': 'project',
         'document_sha256': SHA, 'parent_entity_id': None,
         'status': 'identified', 'identifiers': [], 'source_labels': [],
         'evidence_fact_ids': []},
        {'entity_id': 'line:1', 'entity_type': 'line',
         'document_sha256': SHA, 'parent_entity_id': 'project:1',
         'status': 'identified', 'identifiers': [], 'source_labels': [],
         'evidence_fact_ids': []},
    ]
    facts = [_fact('line.name', 'line:1', 'ВЛ 0,4 кВ Л.1')]
    for field_key, entity_id, value, block_index in extra_facts:
        facts.append(_fact(field_key, entity_id, value, block_index))

    rows = [{'row': 4, 'entity_id': 'project:1', 'description': 'project'},
            {'row': 5, 'entity_id': 'line:1', 'description': 'line'}]
    proofs = {}
    for index, label in enumerate(supports):
        entity = f'support:{index + 1}'
        entities.append({
            'entity_id': entity, 'entity_type': 'support',
            'document_sha256': SHA, 'parent_entity_id': 'line:1',
            'status': 'identified', 'identifiers': [], 'source_labels': [],
            'evidence_fact_ids': [],
        })
        facts.append(_fact('support.drawing_label', entity, label, index))
        if index < len(support_rows) and support_rows[index] is not None:
            rows.append({'row': support_rows[index], 'entity_id': entity,
                         'description': 'Опора'})
        if parent_proof:
            proofs[entity] = {
                'line_id': 'line:1', 'circuit': '1',
                'evidence_refs': [f'p1:native_text:{index}'],
            }
    for row in occupied:
        rows.append({'row': row, 'entity_id': f'occupied:{row}',
                     'description': 'занято'})

    review = {'sheet': SHEET, 'rows': rows}
    if parent_proof:
        review['support_parent_proofs'] = proofs
    bindings = {'bindings': [], 'row_entities': {}}
    profile = _profile()
    artifact = {
        'schema_version': '1.0.0', 'source_document_sha256': SHA,
        'extracted_sha256': _digest(extracted),
        'profile_sha256': _digest(profile),
        'profile_id': profile['profile_id'], 'sheet': SHEET,
        'provider': 'replay', 'model': 'offline-repeat-equipment-contract',
        'prompt_version': PROMPT_VERSION, 'items': list(items),
        'questions': [], 'rejected_items': [],
    }
    return extracted, {
        'schema_version': '1.0', 'document': document, 'facts': facts,
        'derivations': [], 'review_issues': [], 'entities': entities,
    }, bindings, review, profile, artifact


def _apply(blocks, items, **kwargs):
    args = _build(blocks, items, **kwargs)
    facts, bindings, review = apply_semantic_mapping(*args)
    return facts, bindings, review


def _state(blocks, items, **kwargs):
    facts, _bindings, review = _apply(blocks, items, **kwargs)
    return _equipment_state(facts, review)


def _equipment_state(facts, review):
    """Project entities to parent / field values / placement row.

    Generated entity ids are intentionally not asserted: the contract is
    about ownership and placement, not about a particular id spelling.
    """
    parents = {entity['entity_id']: entity['parent_entity_id']
               for entity in facts['entities']
               if entity['entity_type'] == 'equipment'}
    fields = {}
    for fact in facts['facts']:
        if fact['field_key'].startswith('equipment.'):
            fields.setdefault(fact['entity_id'], {}).setdefault(
                fact['field_key'], []).append(fact['normalized_value'])
    rows = {row['entity_id']: row['row'] for row in review['rows']}
    return sorted(
        ({'parent': parents[entity], 'fields': values,
          'row': rows.get(entity)}
         for entity, values in fields.items()),
        key=lambda entry: (str(entry['parent']), str(entry['row']),
                           repr(entry['fields'])),
    )


def _pairs(state):
    """All (mark, quantity) combinations that share one equipment entity."""
    result = []
    for entry in state:
        marks = entry['fields'].get('equipment.mark', [])
        quantities = entry['fields'].get('equipment.quantity', [])
        for mark in marks:
            for quantity in quantities:
                result.append((mark, quantity))
    return result


def _assert_installation_values_not_crossed(state):
    crossed = [(mark, quantity) for mark, quantity in _pairs(state)
               if 'A1' in mark and str(quantity) == '7']
    assert not crossed, (
        'the mark of A1 received the count of B2: ' + repr(crossed)
        + '; full state: ' + repr(state))


# ---------------------------------------------------------------------------
# A1/B2 in one proof fragment, and proposal-order invariance
# ---------------------------------------------------------------------------

A1B2_BLOCKS = [
    'Опора №1.',
    'Опора №1. Монтаж ВЩУ поз. A1: 1 шт. Монтаж ВЩУ поз. B2: 7 шт.',
]


def _a1b2_items(reverse=False):
    items = [
        _equipment('equipment.mark', 'ВЩУ поз. A1', 'ВЩУ поз. A1',
                   'ВЩУ поз. A1', None, 'verbatim', 1),
        _equipment('equipment.quantity', 'ВЩУ поз. B2', '7', '7', 'шт',
                   'numeric', 1),
    ]
    if reverse:
        items.reverse()
    return items


@pytest.mark.parametrize('reverse', [False, True])
def test_a1_b2_mark_and_quantity_never_share_one_installation(reverse):
    facts, bindings, review = _apply(A1B2_BLOCKS, _a1b2_items(reverse))
    state = _equipment_state(facts, review)

    _assert_installation_values_not_crossed(state)


@pytest.mark.parametrize('reverse', [False, True])
def test_a1_b2_confirmed_mark_is_not_dropped_by_the_pairing_guard(reverse):
    # Separating the two installations must not throw away the confirmed A1
    # designation while keeping B2's number.  A count-only equipment row with
    # no link to B2 is not a replacement for the confirmed mark.
    facts, bindings, review = _apply(A1B2_BLOCKS, _a1b2_items(reverse))
    state = _equipment_state(facts, review)

    marks = [mark for entry in state
             for mark in entry['fields'].get('equipment.mark', [])]
    assert any('A1' in mark for mark in marks), (
        'the confirmed A1 mark was dropped: ' + repr(state))
    for entry in state:
        if '7' in [str(value) for value in entry['fields'].get(
                'equipment.quantity', [])]:
            assert not any('A1' in mark for mark in
                           entry['fields'].get('equipment.mark', [])), (
                'B2 count 7 is bound to the A1 equipment row: ' + repr(state))


def test_a1_b2_result_is_invariant_under_proposal_permutation():
    forward = _state(A1B2_BLOCKS, _a1b2_items(False))
    reverse = _state(A1B2_BLOCKS, _a1b2_items(True))

    def ownership(state):
        return sorted((entry['parent'],
                       tuple(entry['fields'].get('equipment.mark', [])),
                       tuple(str(value) for value in
                             entry['fields'].get('equipment.quantity', [])))
                      for entry in state)

    assert ownership(forward) == ownership(reverse), (
        'proposal order changed equipment ownership: '
        'forward=' + repr(ownership(forward)) + ' reverse=' + repr(ownership(reverse)))
    _assert_installation_values_not_crossed(forward)
    _assert_installation_values_not_crossed(reverse)


# ---------------------------------------------------------------------------
# Missing and positive links across sources
# ---------------------------------------------------------------------------

def test_unlinked_mark_and_count_from_two_sources_stay_separate():
    blocks = [
        'Опора №1.',
        'Опора №1. Монтаж ВЩУ-1.',
        'Опора №1. Количество: 7 шт.',
    ]
    items = [
        _equipment('equipment.mark', 'ВЩУ-1', 'ВЩУ-1', 'ВЩУ-1', None,
                   'verbatim', 1),
        _equipment('equipment.quantity', 'ВЩУ-2', '7', '7', 'шт',
                   'numeric', 2),
    ]
    state = _state(blocks, items)

    # No quotation proves that the number 7 belongs to the A1 cabinet.
    _assert_installation_values_not_crossed(state)
    mark_owners = [entry for entry in state
                   if any('ВЩУ-1' == mark for mark in
                          entry['fields'].get('equipment.mark', []))]
    assert len(mark_owners) == 1, (
        'the ВЩУ-1 mark must remain one object: ' + repr(state))
    assert not mark_owners[0]['fields'].get('equipment.quantity'), (
        'an unlinked count was attached to the ВЩУ-1 mark: ' + repr(state))
    # If the count is kept at all, it is a separate object without a borrowed
    # mark; if the implementation withholds it, there is no quantity fact.
    for entry in state:
        if entry['fields'].get('equipment.quantity'):
            assert not entry['fields'].get('equipment.mark'), (
                'a count without a proven link received a mark: ' + repr(state))


def test_positively_linked_mark_and_count_from_two_sources_join():
    blocks = [
        'Опора №1.',
        'Опора №1. Монтаж ВЩУ-1.',
        'Опора №1. ВЩУ-1 — 7 шт.',
    ]
    items = [
        _equipment('equipment.mark', 'ВЩУ-1', 'ВЩУ-1', 'ВЩУ-1', None,
                   'verbatim', 1),
        _equipment('equipment.quantity', 'ВЩУ-1', '7', '7', 'шт', 'numeric', 2),
    ]
    state = _state(blocks, items)

    # Both citations literally name the same installation id, so the join is
    # proven: one object, one mark, one numeric count.
    assert _pairs(state) == [('ВЩУ-1', '7')], (
        'a positively linked mark/count did not join: ' + repr(state))
    assert len(state) == 1 and state[0]['parent'] == 'support:1'


# ---------------------------------------------------------------------------
# Repeated and related sources describe one physical object
# ---------------------------------------------------------------------------

def test_related_title_specification_and_installation_blocks_keep_one_cabinet():
    blocks = [
        'Опора №1.',
        'Опора №1. Том 55. Щит учета НКУ-ЩУ-1-4.',
        'Опора №1. Спецификация: НКУ-ЩУ-1-4.',
        'Опора №1. Монтаж НКУ-ЩУ-1-4 — 1 шт.',
    ]
    items = [
        _equipment('equipment.name', 'НКУ-ЩУ-1-4', 'Щит учета',
                   'Щит учета', None, 'substring', 1),
        _equipment('equipment.mark', 'НКУ-ЩУ-1-4', 'НКУ-ЩУ-1-4',
                   'НКУ-ЩУ-1-4', None, 'verbatim', 2),
        _equipment('equipment.quantity', 'НКУ-ЩУ-1-4', '1', '1', 'шт',
                   'numeric', 3),
    ]
    state = _state(blocks, items)

    assert len(state) == 1, (
        'one cabinet repeated in related sources became several objects: '
        + repr(state))
    entry = state[0]
    assert entry['parent'] == 'support:1'
    assert entry['fields']['equipment.mark'] == ['НКУ-ЩУ-1-4']
    assert entry['fields']['equipment.name'] == ['Щит учета']
    assert entry['fields']['equipment.quantity'] == ['1']
    assert entry['row'] is not None, 'one cabinet needs one placement row'


# ---------------------------------------------------------------------------
# Local field failure
# ---------------------------------------------------------------------------

def test_one_invalid_field_is_quarantined_without_cancelling_valid_proposals():
    blocks = [
        'Опора №1.',
        'Опора №1. Монтаж ВЩУ-1 — 1 шт.',
    ]
    items = [
        _equipment('equipment.mark', 'ВЩУ-1', 'ВЩУ-1', 'ВЩУ-1', None,
                   'verbatim', 1),
        # "8" is not quoted anywhere; only this proposal is invalid.
        _equipment('equipment.quantity', 'ВЩУ-1', '8', '8', 'шт', 'numeric', 1),
    ]
    facts, bindings, review = _apply(blocks, items)
    state = _equipment_state(facts, review)

    assert state and state[0]['fields'].get('equipment.mark') == ['ВЩУ-1'], (
        'the valid independent proposal was cancelled by an invalid one: '
        + repr(state))
    assert not state[0]['fields'].get('equipment.quantity')
    rejected = review['semantic_mapping']['rejected_items']
    assert any(entry['item'].get('field_key') == 'equipment.quantity'
               and entry['reason'] == 'raw_quotation_absent'
               for entry in rejected), (
        'the invalid field was not quarantined locally: ' + repr(rejected))


# ---------------------------------------------------------------------------
# Parents and rows are separate concerns
# ---------------------------------------------------------------------------

def test_proven_parent_without_a_workbook_row_keeps_its_equipment():
    blocks = [
        'Опора №1.',
        'Опора №2.',
        'Опора №2. Монтаж ВЩУ-2.',
    ]
    items = [
        _equipment('equipment.mark', 'ВЩУ-2', 'ВЩУ-2', 'ВЩУ-2', None,
                   'verbatim', 2, parent='№2'),
    ]
    facts, bindings, review = _apply(
        blocks, items, supports=('№1', '№2'), support_rows=(9, None))

    state = _equipment_state(facts, review)
    assert len(state) == 1
    entry = state[0]
    assert entry['parent'] == 'support:2', (
        'a proven rowless parent was replaced or dropped: ' + repr(state))
    assert entry['row'] is None
    assert entry['fields'].get('equipment.mark') == ['ВЩУ-2']
    capacity = review['semantic_mapping']['row_capacity']
    assert [(item['entity_type'], item['row'], item['reason'])
            for item in capacity] == [('equipment', None, 'ROW_CAPACITY_EXCEEDED')]
    assert not any(binding.get('cell', '').startswith('P')
                   for binding in bindings['bindings'])


def test_confirmed_equipment_without_a_free_row_keeps_parent_and_fact():
    blocks = [
        'Опора №1.',
        'Опора №1. Монтаж ВЩУ-1.',
    ]
    items = [
        _equipment('equipment.mark', 'ВЩУ-1', 'ВЩУ-1', 'ВЩУ-1', None,
                   'verbatim', 1),
    ]
    facts, bindings, review = _apply(blocks, items, occupied=(6, 7, 8))

    state = _equipment_state(facts, review)
    assert len(state) == 1
    assert state[0]['parent'] == 'support:1'
    assert state[0]['row'] is None
    assert state[0]['fields'].get('equipment.mark') == ['ВЩУ-1']
    capacity = review['semantic_mapping']['row_capacity']
    assert any(item['entity_type'] == 'equipment'
               and item['reason'] == 'ROW_CAPACITY_EXCEEDED'
               for item in capacity)


# ---------------------------------------------------------------------------
# Control: distinct apparatus on one support stay distinct
# ---------------------------------------------------------------------------

def test_distinct_cabinets_on_one_support_keep_two_entities_and_rows():
    blocks = [
        'Опора №1.',
        'Опора №1. Монтаж ВЩУ-1.',
        'Опора №1. Монтаж ВЩУ-2.',
    ]
    items = [
        _equipment('equipment.mark', 'ВЩУ-1', 'ВЩУ-1', 'ВЩУ-1', None,
                   'verbatim', 1),
        _equipment('equipment.mark', 'ВЩУ-2', 'ВЩУ-2', 'ВЩУ-2', None,
                   'verbatim', 2),
    ]
    state = _state(blocks, items)

    assert len(state) == 2, (
        'distinct apparatus on one support collapsed: ' + repr(state))
    assert {entry['fields']['equipment.mark'][0] for entry in state} == {
        'ВЩУ-1', 'ВЩУ-2'}
    rows = [entry['row'] for entry in state]
    assert None not in rows and len(set(rows)) == 2, (
        'distinct apparatus must not share a placement row: ' + repr(state))
