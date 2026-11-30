"""A resolved prior item must not validate a new insufficiently corroborated reading."""
from copy import deepcopy
from test_relation_bridge import fixture
from ai36_pdf.generic_materials import add_text_table_materials


def test_relation_requiring_independent_reading_is_not_silenced_by_prior_payload():
    args = fixture()
    doc, facts, bindings, review, profile = args
    doc['pages'].append({**deepcopy(doc['pages'][0]), 'page': 2})
    doc['document']['page_count'] = 2
    review['logical_engineering_rows'].append({**deepcopy(review['logical_engineering_rows'][0]), 'page': 2})
    add_text_table_materials(*args)
    assert facts['facts']
    original = deepcopy(review['logical_engineering_rows'][0])
    review['logical_engineering_rows'] = [original]
    # A different material is independently corroborated on both source pages.
    for page in doc['pages']:
        blocks = deepcopy(page['ocr']['blocks'][:4])
        blocks[1]['text'] = 'QZ-2'
        for block in blocks:
            block['bbox_px'][1] += 40
            block['bbox_px'][3] += 40
        page['ocr']['blocks'].extend(blocks)
        review['logical_engineering_rows'].append({**deepcopy(original), 'page': page['page'],
                                                  'mark_raw': 'QZ-2', 'block_indices': [4, 5, 6, 7]})
    add_text_table_materials(*args)
    first = next(relation for relation in review['material_relations'] if relation['mark'] == 'QZ-1')
    assert first['status'] == 'independent_reading_required'
    assert all(relation['status'] == 'resolved' for relation in review['material_relations'] if relation['mark'] == 'QZ-2')
