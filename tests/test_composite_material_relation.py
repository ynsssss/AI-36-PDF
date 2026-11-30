"""Synthetic explicit-parent variants of a saved layout; not project evidence."""
import copy
import json
from pathlib import Path

from ai36_pdf.generic_materials import add_text_table_materials
from ai36_pdf.logical_engineering_rows import reconstruct_engineering_rows


def inputs():
    saved = json.loads((Path(__file__).parent / 'fixtures/native_specification_7161756_p48.json').read_text())
    page = copy.deepcopy(saved['page'])
    # Change the synthetic source itself, never just the proposed row/proof.
    for block in page['native_text']['blocks']:
        block['text'] = block['text'].replace('В таблице 1 даны материалы для стойки СВ 95.', '')
        block['text'] = block['text'].replace('Скрепа для ленты', 'На опоре №7 скрепа для ленты')
    page['page'] = 1
    second = copy.deepcopy(page)
    second['page'] = 2
    doc = {'document': {'sha256': 'a' * 64}, 'pages': [page, second]}
    rows = reconstruct_engineering_rows(doc)['rows']
    selected = [row for row in rows if row.get('mark_raw') == 'NC 20.1']
    assert len(selected) == 2
    facts = {'facts': []}
    bindings = {'bindings': [], 'row_entities': {'S': {'6': 'support:aaaaaaaaaaaa:local:7'}}}
    review = {'sheet': 'S', 'plan_bound_materials': [], 'logical_engineering_rows': selected}
    profile = {'sheets': {'S': {'header_paths': {'AV': 'Прочее'}, 'allowed_write_cells': ['AV6']}}}
    return doc, facts, bindings, review, profile


def test_reconstructed_composite_parent_preserves_fractional_packs():
    args = inputs()
    add_text_table_materials(*args)
    assert len(args[3]['material_relations']) == 2
    payload = json.loads(args[1]['facts'][0]['normalized_value'])
    assert payload['items'][0]['quantity'] == 0.08
    assert payload['items'][0]['unit'] == 'упак'
    assert len(payload['items']) == 1
    assert args[2]['bindings'][0]['cell'] == 'AV6'


def test_forged_composite_value_cannot_borrow_source_proof():
    args = inputs()
    for row in args[3]['logical_engineering_rows']:
        row['quantity_raw'] = '0,09'
    add_text_table_materials(*args)
    assert not args[3]['material_relations']
    assert not args[1]['facts']


def test_composite_type_scope_stays_unallocated():
    args = inputs()
    for row in args[3]['logical_engineering_rows']:
        row['scope'] = 'support_type'
    add_text_table_materials(*args)
    assert not args[3]['material_relations']
    assert not args[1]['facts']
