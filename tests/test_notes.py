"""Notes collector contracts; saved v4 source regression runs when available."""
import copy
import json
from pathlib import Path

import pytest

from ai36_pdf.notes import collect_notes
SHA = 'a' * 64


def run(review, facts=None, mapped=None):
    return collect_notes({'document': {'sha256': SHA}}, facts or {'document': {'sha256': SHA}, 'facts': []}, review, mapped or {})


def row(**kw):
    return dict(page=1, block_indices=[3, 2], raw_text='Исходник\n2/4,0', quantity_evidence=[{'raw_text': '2/4,0', 'prior_readings': [{'raw_text': '24,0'}]}], **kw)


def test_literals_alternatives_and_read_only_idempotence():
    review = {'engineering_items': [row(status='ambiguous')]}
    original = copy.deepcopy(review)
    notes = run(review)
    assert run(review) == notes and review == original
    assert 'Исходник\n2/4,0' in notes[0]['raw_text']
    assert '24,0' in notes[0]['raw_text']
    assert notes[0]['source_position']['block_indices'] == [2, 3]
    assert run({'engineering_items': review['engineering_items'] * 2}) == notes


def test_disposition_join_compound_and_terminal_not_filtered():
    r = row(status='ambiguous')
    d = {'page': 1, 'source_item_id': 'existing-id', 'evidence_refs': [r], 'disposition': 'work_without_mark', 'terminal': True}
    notes = run({'engineering_items': [r], 'logical_engineering_rows': [r], 'engineering_dispositions': [d]})
    assert len(notes) == 1 and '2/4,0' in notes[0]['raw_text']
    assert notes[0]['source_id'] == 'existing-id'
    d['disposition'] = 'type_reference'
    assert run({'engineering_dispositions': [d]})


def test_resolved_sibling_excluded_but_remaining_issue_kept():
    r = row(status='readable')
    d = {'evidence_refs': [r], 'disposition': 'written'}
    review = {'engineering_items': [r], 'engineering_dispositions': [d]}
    assert run(review) == []
    review['logical_engineering_issues'] = [{'page': 1, 'block_indices': [2, 3], 'code': 'quantity_conflict'}]
    assert len(run(review)) == 1


def test_unsupported_without_items_and_unavailable_raw():
    note = run({'engineering_issues': [{'page': 3, 'code': 'unsupported_layout'}]})[0]
    assert note['reason'] == 'unsupported_layout' and 'недоступен' in note['raw_text']


def test_parent_claim_refused_and_selected_exact_source_allowed():
    r = row(status='quantity_unresolved', parent_reference='support:plan:7', parent_entity_id='forged')
    assert run({'engineering_items': [r]})[0]['parent_entity_id'] is None
    fact = {'fact_id': 'f', 'entity_id': 'support:7', 'status': 'present', 'resolution': {'status': 'selected'}, 'provenance': [{'document_sha256': SHA, 'page': 1, 'block_indices': [2, 3]}]}
    notes = run({'engineering_items': [r]}, {'facts': [fact]})
    assert notes[0]['parent_entity_id'] == 'support:7'
    fact['provenance'][0]['document_sha256'] = 'foreign'
    assert run({'engineering_items': [r]}, {'facts': [fact]})[0]['parent_entity_id'] is None


@pytest.mark.parametrize('quantity', ['?', '0,5', '2/4,0'])
def test_quantity_not_resolved_by_notes(quantity):
    notes = run({'engineering_items': [row(status='quantity_unresolved', quantity_raw=quantity)]})
    assert quantity in notes[0]['raw_text']


def test_pdf_only_no_foreign_or_metadata_values_or_question_leak():
    candidate = {'raw_value': 'PDF alternative', 'provenance': [{'document_sha256': SHA, 'page': 2, 'block_index': 1}]}
    external = {'raw_value': 'SECRET_EXTERNAL', 'source_role': 'metadata', 'provenance': [{'page': 2}]}
    foreign = {'raw_value': 'FOREIGN', 'provenance': [{'document_sha256': 'other', 'page': 2}]}
    facts = {'facts': [{'status': 'conflict', 'candidates': [candidate, external, foreign]}]}
    notes = run({'questions': [{'question': 'SECRET_EXTERNAL', 'evidence_refs': candidate['provenance'], 'reason_code': 'review_required'}]}, facts)
    text = json.dumps(notes)
    assert 'SECRET_EXTERNAL' not in text and 'FOREIGN' not in text
    assert 'PDF alternative' in text


def test_long_text_not_truncated_and_allowed_omission_honest():
    literal = 'я' * 40000
    notes = run({'engineering_dispositions': [{'page': 1, 'raw_text': literal, 'disposition': 'customer_allows_omission', 'terminal': True}]})
    assert literal in notes[0]['text'] and notes[0]['reason'] == 'customer_allows_omission'


def test_actual_ilyin_v4_compound():
    root = Path('/Users/sanzensekai/Documents/AI-36-PDF/artifacts/deliveries/agent_correction.v1/verified.v4/ilyin')
    if not root.exists():
        pytest.skip('Saved verified.v4 fixture not installed')
    review = json.loads((root / 'filled.review.json').read_text())
    facts = json.loads((root / 'filled.facts.json').read_text())
    notes = collect_notes({'document': facts['document']}, facts, review, {})
    compound = [n for n in notes if n['reason'] == 'work_without_mark' and '2/4,0' in n['raw_text']]
    assert compound and compound[0]['source_id'] == review['engineering_dispositions'][0]['source_item_id']
    assert len({n['note_id'] for n in notes}) == len(notes)


def test_native_positions_do_not_merge_or_allocate_by_page_alone():
    native=[{'page':2,'native_block_indices':[i],'raw_text':f'native {i}', 'status':'ambiguous'} for i in [1,2]]
    facts={'facts':[{'fact_id':'coarse','entity_id':'support:7','status':'present',
        'resolution':{'status':'selected'},'provenance':[{'page':2}]}]}
    notes=run({'engineering_items':native},facts)
    assert len(notes)==2
    assert all(n['parent_entity_id'] is None for n in notes)
    assert {tuple(n['source_position']['native_block_indices']) for n in notes}=={(1,),(2,)}


def test_document_level_unknown_targets_are_retained_without_inventing_pdf_text():
    notes=run({'questions':[{'reason_code':'policy_unconfirmed','header':'Координаты / CRS',
        'targets':[{'sheet':'S','cell':'R4'}],'question':'EXTERNAL_VALUE'}]})
    assert len(notes)==1 and notes[0]['source_position']['page'] is None
    assert 'CRS' in notes[0]['text'] and 'EXTERNAL_VALUE' not in notes[0]['text']
    assert notes[0]['parent_entity_id'] is None


def test_numeric_conflict_alternatives_survive_literal_representation():
    notes=run({'engineering_issues':[{'page':1,'code':'quantity_conflict',
        'alternatives':[{'quantity':2,'unit':'шт'},{'quantity':3,'unit':'м'}]}]})
    assert '2' in notes[0]['raw_text'] and '3' in notes[0]['raw_text']
    assert 'шт' in notes[0]['raw_text'] and 'м' in notes[0]['raw_text']
