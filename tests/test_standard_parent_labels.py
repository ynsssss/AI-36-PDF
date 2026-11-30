"""Drawing parent labels must identify one complete support, never a prefix/list."""
import pytest
from test_standard_applications import build_fixture, _page, _validate


@pytest.mark.parametrize('label', ['№1A', '№1а', '№1,2', '№1–2', '№1 / №2',
                                  '№1 и 2', '№1 или 2', '№1 по 2', '№1; 2'])
def test_ambiguous_or_partial_drawing_parent_is_rejected(tmp_path, label):
    extracted, rows, entities, record = build_fixture(tmp_path)
    blocks = _page(extracted, 40)['ocr']['blocks']
    blocks[-1]['text'] = label
    association = record['parent_association']
    association['raw_text'] = ' '.join(block['text'] for block in blocks)
    association['evidence'] = [{'text': block['text'], 'bbox_px': block['bbox_px']}
                               for block in blocks]
    result = _validate(extracted, rows, entities, [record])
    assert result['accepted'] == 0
    assert not result['relations']


@pytest.mark.parametrize('label', ['№1', '№1.', '№1, монтаж выполнен'])
def test_complete_drawing_parent_with_sentence_punctuation_is_accepted(tmp_path, label):
    extracted, rows, entities, record = build_fixture(tmp_path)
    blocks = _page(extracted, 40)['ocr']['blocks']
    blocks[-1]['text'] = label
    association = record['parent_association']
    association['raw_text'] = ' '.join(block['text'] for block in blocks)
    association['evidence'] = [{'text': block['text'], 'bbox_px': block['bbox_px']}
                               for block in blocks]
    result = _validate(extracted, rows, entities, [record])
    assert result['accepted'] == 1
    assert len(result['relations']) == 7


def test_standard_material_labels_are_local_but_full_chain_is_retained(tmp_path):
    import json
    from ai36_pdf.generic_materials import add_text_table_materials
    extracted, rows, entities, record = build_fixture(tmp_path)
    validated = _validate(extracted, rows, entities, [record])
    facts = {'facts': []}
    bindings = {'bindings': [], 'row_entities': entities}
    sheet = 'ВЛ-0,4кВ'
    review = {'sheet': sheet, 'logical_engineering_rows': rows, 'plan_bound_materials': []}
    profile = {'sheets': {sheet: {'header_paths': {'AV': 'Прочее'}, 'allowed_write_cells': ['AV5']}}}
    add_text_table_materials(extracted, facts, bindings, review, profile,
                             extra_relations=validated['relations'])
    payload = json.loads(facts['facts'][0]['normalized_value'])
    assert len(payload['items']) == 7
    assert all(len(item['raw_labels']) == 1 for item in payload['items'])
    assert not any('|Monmax HKS' in label for item in payload['items'] for label in item['raw_labels'])
    chain = facts['facts'][0]['provenance'][0]['config']['relation_evidence']
    assert len(chain) == 5
    assert chain[3]['raw_ocr_quantity'] == '4'
    assert chain[3]['literal_quantity'] == '1'
