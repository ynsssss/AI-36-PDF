import copy
import json
from pathlib import Path

import pytest

from ai36_pdf.logical_engineering_rows import reconstruct_engineering_rows


def fixture():
    return json.loads((Path(__file__).parent / 'fixtures/native_work_stream_7161839_p51.json').read_text())


def test_whole_block_work_stream_preserves_subitems_and_raw_offsets():
    source = fixture()
    original = copy.deepcopy(source)
    rows = reconstruct_engineering_rows(source)['rows']
    assert len(rows) == 9
    assert [(r['position_raw'], r['quantity_raw'], r['unit_raw']) for r in rows] == [
        ('1', '26', 'м'), ('2', '-', 'шт'), ('2', '1', 'шт'),
        ('3', '26', 'м'), ('4', '4', 'присоед'), ('5', '1', 'шт'),
        ('6', '-', 'шт'), ('7', '-', 'м²'), ('8', '0,75', 'м³')]
    for row in rows:
        assert row['native_block_indices'] == [5]
        assert row['parent_reference'] is None
        assert row['scope'] == 'project_total'
        assert row['bbox_pt'] == source['pages'][0]['native_text']['blocks'][5]['bbox_pt']
        for role, offsets in row['composite_proof']['source_text_offsets'].items():
            assert ' '.join(row['raw_text'][slice(*offsets)].split()) == ' '.join(row[role + '_raw'].split())
        assert row['status'] == ('ambiguous' if row['quantity_raw'] == '-' else 'readable')
    assert source == original


@pytest.mark.parametrize('fault', ['reversed_header', 'missing_unit', 'two_headers', 'extra_position'])
def test_unproven_stream_layout_is_not_accepted(fault):
    source = fixture()
    blocks = source['pages'][0]['native_text']['blocks']
    if fault == 'reversed_header':
        blocks[5]['text'] = blocks[5]['text'].replace('Кол.\nЕд. изм. Примечание', 'Ед. изм.\nКол. Примечание')
    elif fault == 'missing_unit':
        blocks[5]['text'] = blocks[5]['text'].replace('26\nм\n2', '26\n2')
    elif fault == 'two_headers':
        blocks.append(copy.deepcopy(blocks[5]))
    else:
        blocks[5]['text'] = blocks[5]['text'].replace('Строительная длина', '99\nСтроительная длина')
    rows = reconstruct_engineering_rows(source)['rows']
    assert not any(r.get('composite_proof', {}).get('kind') == 'native_work_stream_lines' for r in rows)


def test_page_number_is_not_a_layout_rule():
    source = fixture()
    source['pages'][0]['page'] = 213
    rows = reconstruct_engineering_rows(source)['rows']
    assert len(rows) == 9
    assert all(row['page'] == 213 for row in rows)


def test_intervening_table_title_prevents_borrowing_body():
    source = fixture()
    source['pages'][0]['native_text']['blocks'].append({
        'text': 'Спецификация', 'bbox_pt': [807, 236, 810, 389], 'block_type': 0})
    rows = reconstruct_engineering_rows(source)['rows']
    assert not any(r.get('composite_proof', {}).get('kind') == 'native_work_stream_lines' for r in rows)


def test_compound_quantity_is_retained_but_not_readable():
    source = fixture()
    block = source['pages'][0]['native_text']['blocks'][5]
    block['text'] = block['text'].replace('26\nм\n2', '3/24\nм\n2')
    rows = reconstruct_engineering_rows(source)['rows']
    row = next(r for r in rows if r['position_raw'] == '1')
    assert row['quantity_raw'] == '3/24'
    assert row['status'] == 'ambiguous'
