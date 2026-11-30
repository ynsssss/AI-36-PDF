import pytest
from ai36_pdf.compliance_review import finalize_review
from ai36_pdf.engineering_items import engineering_dispositions


@pytest.mark.parametrize('scope,parent,quantity,status,expected', [
    ('plan_support', None, '2', 'readable', 'parent_unresolved'),
    ('plan_support', 'support:1', None, 'readable', 'quantity_unresolved'),
    ('plan_support', 'support:1', '2', 'conflicting_evidence', 'quantity_conflict'),
    ('project_total', None, '2', 'readable', 'aggregate'),
    ('support_type', None, '2', 'readable', 'type_reference'),
    ('plan_support', 'support:1', '2', 'readable', 'other_required'),
])
def test_dispositions(scope, parent, quantity, status, expected):
    source = {'page': 1, 'block_indices': [2], 'item_kind': 'specification_row',
              'scope': scope, 'parent_reference': parent, 'quantity_raw': quantity,
              'mark_raw': 'QZ', 'status': status}
    result = engineering_dispositions({'facts': []}, {'engineering_items': [source]}, {'writes': []})[0]
    assert result['disposition'] == expected
    if expected == 'other_required':
        assert result['category'] == 'other'
    if expected == 'quantity_conflict':
        assert result['owner'] == 'engineer'


def test_scoped_grounding_exclusions_are_field_specific_and_do_not_close_section():
    digest = '161c0310679bc018945aa070d5f794c8161ffca4011c341acea76dadcc808594'
    source = {'page': 26, 'block_indices': [22], 'item_kind': 'specification_row',
              'scope': 'support_category', 'description_raw': 'Заземляющий спуск',
              'quantity_raw': '3', 'unit_raw': 'м', 'mark_raw': None}
    facts = {'document': {'sha256': digest}, 'facts': []}
    entry = engineering_dispositions(facts, {'engineering_items': [source]}, {'writes': []})[0]
    assert entry['excluded_fields'] == ['quantity_raw', 'unit_raw']
    assert entry['rule_ids'] == ['havan.grounding-downlead-only']
    assert entry['disposition'] == 'grounding_section_unresolved'
    assert not entry['terminal']
    assert entry['owner'] == 'engineer'
    facts['document']['sha256'] = 'b'*64
    other = engineering_dispositions(facts, {'engineering_items': [source]}, {'writes': []})[0]
    assert other['excluded_fields'] == []


def test_chulpanovo_omission_is_exact_source_scoped():
    digest = 'e61ade0bac2e494c2872dedc8159deb1f3e1c73ba0b7d0092965d9566a36442a'
    source = {'page': 36, 'block_indices': [2], 'item_kind': 'specification_row',
              'scope': 'project_total', 'description_raw': 'Заземляющий проводник(спуск по телу опоры)'}
    for document, page, expected in [(digest, 36, 'allowed_omission'),
                                     ('b'*64, 36, 'aggregate'), (digest, 35, 'aggregate')]:
        result = engineering_dispositions({'document': {'sha256': document}, 'facts': []},
            {'engineering_items': [{**source, 'page': page}]}, {'writes': []})[0]
        assert result['disposition'] == expected
        if expected == 'allowed_omission':
            assert result['terminal']
            assert result['rule_ids'] == ['chulpanovo.grounding-parent-review']



@pytest.mark.parametrize('state,expected', [('slot_overflow', 'slot_overflow'),
    ('slot_occupied', 'slot_occupied'), ('candidate_for_mapper', 'policy_rejection')])
def test_slot_and_policy_failures_are_addressed(state, expected):
    source = {'page': 1, 'block_indices': [2], 'item_kind': 'plan_callout',
              'scope': 'plan_support', 'parent_reference': 'support:1',
              'quantity_raw': '2', 'mark_raw': 'QZ'}
    fact = {'fact_id': 'f', 'entity_id': 'support:1', 'field_key': 'material.contact.1.mark',
            'normalized_value': 'QZ', 'provenance': [{'document_sha256': 'a', 'page': 1}]}
    review = {'engineering_items': [source], 'material_resolution': [
        {'parent_entity_id': 'support:1', 'mark': 'QZ', 'status': state, 'category': 'contact'}]}
    result = engineering_dispositions({'document': {'sha256': 'a'}, 'facts': [fact]}, review,
             {'writes': [], 'review_issues': [{'affected_paths': ['/facts/f'], 'rule_id': 'gate'}]})[0]
    assert result['disposition'] == expected
    assert not result['terminal']
    if expected == 'policy_rejection':
        assert 'gate' in result['rule_ids']


def test_chulpanovo_policy_outcome_and_grounding_coverage_are_terminal_only_in_scope():
    digest = 'e61ade0bac2e494c2872dedc8159deb1f3e1c73ba0b7d0092965d9566a36442a'
    facts = {'document': {'sha256': digest}, 'facts': [], 'applied_customer_decisions': [{
        'decision_id': 'customer-answer-9', 'scope': {'document_sha256': digest, 'pages': [36]},
        'rules': [{'rule_id': 'chulpanovo.grounding-parent-review', 'outcome': 'open'}]}]}
    review = {'sheet': 'S', 'questions': [], 'cell_coverage': [{
        'cell': 'Z1', 'status': 'policy_unconfirmed', 'header': 'Сечение стального заземляющего проводника'}]}
    finalize_review(facts, review, {'writes': []})
    assert review['questions'] == []
    assert review['cell_coverage'][0]['status'] == 'allowed_omission'
    assert review['customer_decision_outcomes'][0]['status'] == 'allowed_omission'
    original = {'question': 'grounding parent needed', 'cells': 'Z1',
                'field_keys': ['grounding.conductor_section']}
    review = {'sheet': 'S', 'questions': [original], 'cell_coverage': []}
    finalize_review(facts, review, {'writes': []})
    assert review['questions'] == []
    assert review['question_history'] == [original]


def test_havan_other_grounding_rows_exclude_counts_without_excluding_section():
    facts = {'document': {'sha256': '161c0310679bc018945aa070d5f794c8161ffca4011c341acea76dadcc808594'}, 'facts': []}
    source = {'page': 26, 'block_indices': [2], 'item_kind': 'specification_row',
              'scope': 'support_category', 'description_raw': 'Круг Ф8, ГОСТ 2590-86',
              'quantity_raw': None, 'quantity_evidence': [{'raw_text': '3/3'}]}
    entry = engineering_dispositions(facts, {'engineering_items': [source]}, {'writes': []})[0]
    assert entry['excluded_fields'] == ['quantity_raw', 'unit_raw', 'quantity_evidence']
    assert entry['disposition'] == 'type_reference'
    assert 'section' not in entry['excluded_fields']


def test_nonnumeric_count_is_not_proven_for_other():
    source = {'page': 1, 'block_indices': [2], 'item_kind': 'plan_callout',
              'scope': 'plan_support', 'parent_reference': 'support:1',
              'quantity_raw': 'с', 'mark_raw': 'QZ'}
    result = engineering_dispositions({'facts': []}, {'engineering_items': [source]}, {'writes': []})[0]
    assert result['disposition'] == 'quantity_unresolved'


def test_mark_write_without_quantity_write_is_not_terminal():
    source = {'page': 1, 'block_indices': [2], 'item_kind': 'plan_callout',
              'scope': 'plan_support', 'parent_reference': 'support:1',
              'quantity_raw': '2', 'mark_raw': 'QZ'}
    fact = {'fact_id': 'f', 'entity_id': 'support:1', 'field_key': 'material.contact.1.mark',
            'normalized_value': 'QZ', 'provenance': [{'document_sha256': 'a', 'page': 1}]}
    result = engineering_dispositions({'document': {'sha256': 'a'}, 'facts': [fact]},
        {'engineering_items': [source]}, {'writes': [{'fact_id': 'f', 'sheet': 'S', 'cell': 'AB1'}]})[0]
    assert result['disposition'] == 'physical_write_partial'
    assert not result['terminal']


def test_unrelated_material_write_cannot_close_source_item():
    source = {'page': 1, 'block_indices': [2], 'item_kind': 'plan_callout',
              'scope': 'plan_support', 'parent_reference': 'support:1',
              'quantity_raw': '2', 'mark_raw': 'QZ'}
    fact = {'fact_id': 'f', 'entity_id': 'support:1', 'field_key': 'material.contact.1.mark',
            'normalized_value': 'DIFFERENT', 'provenance': [{'document_sha256': 'a', 'page': 1}]}
    result = engineering_dispositions({'document': {'sha256': 'a'}, 'facts': [fact]},
        {'engineering_items': [source]}, {'writes': [{'fact_id': 'f', 'sheet': 'S', 'cell': 'AB1'}]})[0]
    assert not result['terminal']
    assert result['physical_writes'] == []


def test_written_av_unresolved_quantity_is_not_complete():
    import json
    source = {'page': 1, 'block_indices': [2], 'item_kind': 'plan_callout',
              'scope': 'plan_support', 'parent_reference': 'support:1',
              'quantity_raw': None, 'mark_raw': 'QZ'}
    fact = {'fact_id': 'f', 'entity_id': 'support:1', 'field_key': 'support.other_materials',
            'normalized_value': json.dumps({'items': [{'mark_raw': 'QZ', 'quantity': None}]}),
            'provenance': [{'document_sha256': 'a', 'page': 1}]}
    result = engineering_dispositions({'document': {'sha256': 'a'}, 'facts': [fact]},
        {'engineering_items': [source], 'cell_coverage': [
            {'fact_id': 'f', 'resolution_status': 'unresolved'}]},
        {'writes': [{'fact_id': 'f', 'sheet': 'S', 'cell': 'AV1'}]})[0]
    assert result['disposition'] == 'written_quantity_unresolved'
    assert not result['terminal']
    assert result['physical_writes'] == [{'sheet': 'S', 'cell': 'AV1'}]


def test_finalize_addresses_work_and_retains_source_identity_across_reordering():
    work = {'page': 23, 'block_indices': [8, 9], 'item_kind': 'work_row',
            'scope': 'project_total', 'description_raw': 'Монтаж оборудования',
            'quantity_raw': '2', 'mark_raw': None}
    other = {**work, 'page': 24, 'block_indices': [10]}
    def run(items):
        review = {'sheet': 'S', 'questions': [], 'engineering_items': items}
        finalize_review({'document': {'sha256': 'a'*64}, 'facts': []}, review, {'writes': []})
        return review
    first, second = run([work, other]), run([other, work])
    a, b = first['engineering_dispositions'][0], second['engineering_dispositions'][1]
    assert a['source_item_id'] == b['source_item_id']
    assert a['disposition'] == 'work_without_mark'
    assert a['evidence_refs'] and a['owner'] == 'developer'
    assert first['status'] == 'technical_review_required'
    assert first['review_items'][0]['source_item_id'] == a['source_item_id']
