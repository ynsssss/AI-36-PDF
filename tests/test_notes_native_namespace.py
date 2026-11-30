"""Native/OCR namespaces and exact selected-fact attachment."""
from ai36_pdf.notes import collect_notes
SHA = "a" * 64

def test_selected_fact_config_evidence_id_attaches_only_exact_sanitized_locator():
    extracted = {'document': {'sha256': SHA}, 'pages': [
        {'page': 2, 'ocr': {'blocks': [{'text': 'CELL'}]},
         'native_text': {'blocks': [{'text': 'NATIVE CELL'}]}}]}
    r = {'page': 2, 'block_indices': [0], 'raw_text': 'CELL', 'status': 'ambiguous'}

    def parent(evidence_id, page=2):
        fact = {'fact_id': 'f', 'entity_id': 'support:7', 'status': 'present',
                'resolution': {'status': 'selected'},
                'provenance': [{'document_sha256': SHA, 'page': page,
                                'config': {'evidence_id': evidence_id}}]}
        return collect_notes(extracted, {'document': {'sha256': SHA}, 'facts': [fact]},
                             {'engineering_items': [r]}, {})[0]['parent_entity_id']

    assert parent('p2:ocr:0') == 'support:7'
    assert parent('p1:ocr:0') is None
    assert parent('p2:native_text:0') is None




def test_native_only_page_evidence_recovers_native_literal_not_missing_text():
    digest = 'a' * 64
    source = {'document': {'sha256': digest}, 'pages': [
        {'page': 4, 'ocr': {'blocks': []},
         'native_text': {'blocks': [{'text': 'Скрепа NC 20.1 — 0,08 упак.'}]}}]}
    review = {'unbound_materials': [{
        'source_page': 4, 'status': 'unresolved',
        'evidence': [{'document_sha256': digest, 'page': 4,
                      'source': 'native_text', 'block_index': 0}]}]}
    notes = collect_notes(source, {'facts': []}, review, {})
    assert notes[0]['raw_text'] == 'Скрепа NC 20.1 — 0,08 упак.'
    assert notes[0]['source_position']['native_block_indices'] == [0]
    assert notes[0]['source_position']['block_indices'] == []
    assert 'Исходный текст недоступен' not in notes[0]['raw_text']


def test_same_number_ocr_evidence_resolves_ocr_text_not_native():
    digest = 'a' * 64
    source = {'document': {'sha256': digest}, 'pages': [
        {'page': 1, 'ocr': {'blocks': [{'text': 'OCR CELL'}]},
         'native_text': {'blocks': [{'text': 'NATIVE CELL'}]}}]}
    native = {'document_sha256': digest, 'page': 1, 'source': 'native_text', 'block_index': 0}
    ocr = {'document_sha256': digest, 'page': 1, 'source': 'ocr', 'block_index': 0}
    review = {'unverified_plan_materials': [
        {'status': 'unresolved', 'evidence_refs': [native]},
        {'status': 'unresolved', 'evidence_refs': [ocr]},
    ]}
    notes = collect_notes(source, {'facts': []}, review, {})
    by_namespace = {('native_block_indices' in n['source_position']): n for n in notes}
    assert by_namespace[True]['raw_text'] == 'NATIVE CELL'
    assert by_namespace[False]['raw_text'] == 'OCR CELL'
    assert by_namespace[False]['source_position']['block_indices'] == [0]

def test_explicit_native_indices_do_not_also_borrow_singular_ocr_index():
    from ai36_pdf.notes import _position
    result = _position({"source": "native_text", "page": 1, "native_block_indices": [3], "block_index": 7})
    assert result["native_block_indices"] == [3]
    assert result["block_indices"] == []
