"""Adversarial delivery-review checks for equipment identity and placement.

The reviewed contract: an equipment object is identified by its apparatus
designation *and* its proven parent support, not by the display label alone.
Two proven parents therefore keep two entities and two placements in either
item order; distinct apparatus on one parent must not collapse through the
cabinet alias; a repeated proof adds no second object; a confirmed object
without a free workbook row keeps its facts; and an unknown parent is never
silently attached as a parentless row.

These tests use only the public semantic-mapping entry point and build their
own document/facts/review fixtures, so the same file runs on a frozen
pre-change tree and on the candidate tree:

    PYTHONPATH=<tree>/src python -m pytest -q tests/test_delivery_review_equipment.py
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
SHA = 'a' * 64
SHEET = 'ВЛ-0,4кВ'


def _profile():
    path = ROOT / 'artifacts/templates/canonical_template_profile.v7.json'
    assert path.is_file(), f'profile fixture is missing: {path}'
    return json.loads(path.read_text())


def _fact(field_key, entity_id, value, block_index=0):
    provenance = Provenance(
        SHA, 1, (10, 10, 300, 30), 'direct_text', 'PyMuPDF',
        {'evidence_id': f'p1:native_text:{block_index}'}, 200)
    candidate = Candidate(value, value, None, 'text', 'native_text',
                          (provenance,), None, None, ())
    group = FactGroup(field_key, entity_id, (candidate,), 'selected',
                      rule_id='delivery-review-fixture', selected_candidate_index=0)
    return _fact_from_group(group)


def _build(items, supports=('№1', '№2'), support_rows=(9, 10), occupied=(),
           same_ref=False, parent_proof=True):
    """Build one synthetic page, its facts/bindings/review and an artifact.

    ``items`` are (mark, parent label) equipment marks.
    Each block text names exactly one support, so the parent proof is local to
    the citation.
    """
    blocks = [{'text': f'Опора {label}. Аппарат {label}.', 'bbox_pt': [10, 10 + 30 * i, 300, 30 + 30 * i]}
              for i, label in enumerate(supports)]
    blocks += [{'text': f'Опора {parent}. Монтаж аппарата {mark}.',
                'bbox_pt': [10, 200 + 30 * i, 300, 220 + 30 * i]}
               for i, (mark, parent) in enumerate(items)]
    document = {'path': 'delivery-review-synthetic.pdf', 'sha256': SHA, 'page_count': 1}
    extracted = {
        'document': document,
        'pages': [{'page': 1, 'render': {'dpi': 200},
                   'native_text': {'status': 'usable', 'blocks': blocks},
                   'ocr': {'status': 'skipped', 'blocks': []}}],
    }
    entities = [
        {'entity_id': 'project:1', 'entity_type': 'project', 'document_sha256': SHA,
         'parent_entity_id': None, 'status': 'identified', 'identifiers': [],
         'source_labels': [], 'evidence_fact_ids': []},
        {'entity_id': 'line:1', 'entity_type': 'line', 'document_sha256': SHA,
         'parent_entity_id': 'project:1', 'status': 'identified', 'identifiers': [],
         'source_labels': [], 'evidence_fact_ids': []},
    ]
    facts = [_fact('line.name', 'line:1', 'ВЛ 0,4 кВ Л.1')]
    for index, label in enumerate(supports):
        entity = f'support:{index + 1}'
        entities.append({'entity_id': entity, 'entity_type': 'support',
                         'document_sha256': SHA, 'parent_entity_id': 'line:1',
                         'status': 'identified', 'identifiers': [],
                         'source_labels': [], 'evidence_fact_ids': []})
        facts.append(_fact('support.drawing_label', entity, label, index))

    rows = [{'row': 4, 'entity_id': 'project:1', 'description': 'project'},
            {'row': 5, 'entity_id': 'line:1', 'description': 'line'}]
    for entity, row in zip((f'support:{i + 1}' for i in range(len(supports))), support_rows):
        rows.append({'row': row, 'entity_id': entity, 'description': 'Опора'})
    for row in occupied:
        rows.append({'row': row, 'entity_id': f'occupied:{row}', 'description': 'занято'})

    structured = {'schema_version': '1.0', 'document': document, 'facts': facts,
                  'derivations': [], 'review_issues': [], 'entities': entities}
    review = {'sheet': SHEET, 'rows': rows}
    if parent_proof:
        # Parent proof comes from completion; a row is placement, not proof.
        review['support_parent_proofs'] = {
            f'support:{index + 1}': {'line_id': 'line:1', 'circuit': '1',
                                     'evidence_refs': [f'p1:native_text:{index}']}
            for index in range(len(supports))}
    bindings = {'bindings': [], 'row_entities': {}}

    profile = _profile()
    artifact = {
        'schema_version': '1.0.0', 'source_document_sha256': SHA,
        'extracted_sha256': _digest(extracted), 'profile_sha256': _digest(profile),
        'profile_id': profile['profile_id'], 'sheet': SHEET,
        'provider': 'replay', 'model': 'offline-delivery-review',
        'prompt_version': PROMPT_VERSION, 'questions': [], 'rejected_items': [],
        'items': [
            {'entity_type': 'equipment', 'entity_label': mark,
             'field_key': 'equipment.mark', 'raw_value': mark,
             'normalized_value': mark, 'unit': None,
             'evidence_refs': [f'p1:native_text:{len(supports) if same_ref else len(supports) + index}'],
             'source_page': 1,
             'normalization': 'verbatim',
             'rationale': 'Марка аппарата названа в строке ведомости.',
             'parent_entity_label': parent}
            for index, (mark, parent) in enumerate(items)
        ],
    }
    return extracted, structured, bindings, review, profile, artifact


def _run(items, **kwargs):
    extracted, facts, bindings, review, profile, artifact = _build(items, **kwargs)
    facts, bindings, review = apply_semantic_mapping(
        extracted, facts, bindings, review, profile, artifact)
    return facts, bindings, review


def _projection(facts, bindings, review):
    """Parent/mark/row projection independent of generated entity ids."""
    equipment = {entity['entity_id']: entity['parent_entity_id']
                 for entity in facts['entities'] if entity['entity_type'] == 'equipment'}
    marks = {}
    for fact in facts['facts']:
        if fact['field_key'] == 'equipment.mark' and fact['entity_id'] in equipment:
            marks.setdefault(fact['entity_id'], []).append(fact['normalized_value'])
    rows = {row['entity_id']: row['row'] for row in review['rows']}
    return sorted((equipment[entity], tuple(sorted(values)), rows.get(entity))
                  for entity, values in marks.items())


@pytest.mark.parametrize('order', [('№1', '№2'), ('№2', '№1')])
def test_two_proven_parents_keep_two_equipment_objects_in_both_item_orders(order):
    items = [('РЛНД-1-10', parent) for parent in order]
    facts, bindings, review = _run(items)

    projection = _projection(facts, bindings, review)
    owners = [(parent, marks) for parent, marks, _row in projection]
    assert owners == [('support:1', ('РЛНД-1-10',)),
                      ('support:2', ('РЛНД-1-10',))], (
        'a proven parent must own its apparatus; got ' + repr(projection))
    rows = [row for _parent, _marks, row in projection]
    assert None not in rows and len(set(rows)) == len(rows), (
        'each proven parent needs its own placement: ' + repr(rows))


def test_same_equipment_two_parents_is_order_invariant():
    first = _run([('РЛНД-1-10', '№1'), ('РЛНД-1-10', '№2')])
    second = _run([('РЛНД-1-10', '№2'), ('РЛНД-1-10', '№1')])

    def owners(result):
        return sorted((parent, marks) for parent, marks, _row in _projection(*result))

    assert owners(first) == owners(second) == [('support:1', ('РЛНД-1-10',)),
                                               ('support:2', ('РЛНД-1-10',))]
    rows = [row for _parent, _marks, row in _projection(*first)]
    assert None not in rows and len(set(rows)) == len(rows), (
        'each parent needs its own placement: ' + repr(rows))


def test_distinct_apparatus_on_one_parent_do_not_collapse():
    # Both labels hit the cabinet alias; the designations are still different
    # objects and must not share an entity or a placement.
    facts, bindings, review = _run([('ВЩУ-1', '№1'), ('ВЩУ-2', '№1')])

    projection = _projection(facts, bindings, review)
    assert projection == [('support:1', ('ВЩУ-1',), 6),
                          ('support:1', ('ВЩУ-2',), 7)], (
        'distinct apparatus on the same parent collided: ' + repr(projection))


def test_repeated_proof_from_two_citations_keeps_one_apparatus():
    # The same designation on the same proven support is cited twice from two
    # source blocks. Repetition corroborates the object; it does not create a
    # second physical apparatus or a second workbook row.
    facts, bindings, review = _run([('РЛНД-1-10', '№1'), ('РЛНД-1-10', '№1')])

    equipment = [entity for entity in facts['entities'] if entity['entity_type'] == 'equipment']
    assert len(equipment) == 1, 'repeated proof created a phantom apparatus'
    assert _projection(facts, bindings, review) == [('support:1', ('РЛНД-1-10',), 6)]
    assert equipment[0]['parent_entity_id'] == 'support:1'


def test_identical_duplicate_proposal_adds_no_entity():
    # A byte-identical proposal repeated in the artifact is one object.
    facts, bindings, review = _run([('РЛНД-1-10', '№1'), ('РЛНД-1-10', '№1')],
                                   same_ref=True)

    equipment = [entity for entity in facts['entities'] if entity['entity_type'] == 'equipment']
    assert len(equipment) == 1
    assert _projection(facts, bindings, review) == [('support:1', ('РЛНД-1-10',), 6)]


def test_confirmed_equipment_without_a_free_row_keeps_fact_and_entity():
    facts, bindings, review = _run([('РЛНД-1-10', '№1')],
                                   support_rows=(11, 12), occupied=(6, 7, 8))

    equipment = [entity for entity in facts['entities'] if entity['entity_type'] == 'equipment']
    assert len(equipment) == 1, 'a confirmed object was dropped when the sheet was full'
    assert _projection(facts, bindings, review) == [('support:1', ('РЛНД-1-10',), None)]
    capacity = review['semantic_mapping']['row_capacity']
    assert [(entry['entity_id'], entry['reason']) for entry in capacity] == [
        (equipment[0]['entity_id'], 'ROW_CAPACITY_EXCEEDED')]
    assert not any(binding.get('cell', '').startswith('P') for binding in bindings['bindings'])


def test_confirmed_but_rowless_parent_keeps_identity_without_a_row():
    # support:3 is proven by the completion proof and a drawing-label fact but
    # has no workbook row. Proof of the parent and its placement must not be
    # conflated: the object keeps its parent and reports the missing row.
    facts, bindings, review = _run([('РЛНД-1-10', '№3')],
                                   supports=('№1', '№2', '№3'),
                                   support_rows=(9, 10))

    equipment = [entity for entity in facts['entities'] if entity['entity_type'] == 'equipment']
    assert len(equipment) == 1, 'the apparatus of a proven rowless parent was dropped'
    assert equipment[0]['parent_entity_id'] == 'support:3', (
        'a proven rowless parent must stay the parent, not become None')
    assert _projection(facts, bindings, review) == [('support:3', ('РЛНД-1-10',), None)]
    capacity = review['semantic_mapping']['row_capacity']
    assert [(entry['entity_id'], entry['reason']) for entry in capacity] == [
        (equipment[0]['entity_id'], 'ROW_CAPACITY_EXCEEDED')]


def test_a_planned_row_is_not_parent_proof():
    # The support has a planned workbook row but completion never proved it as
    # a parent. A row is placement, not proof, so the apparatus must not be
    # attached to that support.
    facts, bindings, review = _run([('РЛНД-1-10', '№1')], parent_proof=False)

    assert not [entity for entity in facts['entities'] if entity['entity_type'] == 'equipment'], (
        'a planned row was accepted as parent proof')
    assert any(entry['item']['entity_label'] == 'РЛНД-1-10'
               and entry['reason'] == 'equipment_parent_support_unproven'
               for entry in review['semantic_mapping']['rejected_items'])


def test_unknown_parent_is_rejected_without_entity_or_placement():
    facts, bindings, review = _run([('РЛНД-1-10', '№99')])

    assert not [entity for entity in facts['entities'] if entity['entity_type'] == 'equipment'], (
        'an apparatus was created for an unproven parent')
    assert not any(binding.get('cell', '').startswith(('N', 'P'))
                   for binding in bindings['bindings'])
    assert any(entry['item']['entity_label'] == 'РЛНД-1-10'
               for entry in review['semantic_mapping']['rejected_items'])
