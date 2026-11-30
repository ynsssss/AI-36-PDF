"""Source lookup for saved provenance IDs, without guessing geometry."""
from ai36_pdf.notes import collect_notes


def test_saved_provenance_id_recovers_literal_source():
    digest = 'a' * 64
    source = {'document': {'sha256': digest}, 'pages': [
        {'page': 1, 'native_text': {'blocks': [{'text': 'Скрепа NC 20.1 — 0,08 упак.'}]}}]}
    review = {'engineering_issues': [{'code': 'allocation_not_established', 'evidence': [
        {'document_sha256': digest, 'page': 1, 'config': {'evidence_id': 'p1:native_text:0'}}]}]}
    notes = collect_notes(source, {'facts': []}, review, {})
    assert notes[0]['raw_text'] == 'Скрепа NC 20.1 — 0,08 упак.'
    assert notes[0]['source_position']['native_block_indices'] == [0]


def test_wrong_page_locator_does_not_recover_unrelated_source():
    digest = 'a' * 64
    source = {'document': {'sha256': digest}, 'pages': [
        {'page': 1, 'native_text': {'blocks': [{'text': 'Нельзя заимствовать'}]}}]}
    review = {'engineering_issues': [{'code': 'allocation_not_established', 'evidence': [
        {'document_sha256': digest, 'page': 2, 'config': {'evidence_id': 'p1:native_text:0'}}]}]}
    notes = collect_notes(source, {'facts': []}, review, {})
    assert 'Нельзя заимствовать' not in notes[0]['raw_text']
