"""Read back cabinet ownership through the registered Excel exporter."""
import json
from pathlib import Path

import pytest
from openpyxl import load_workbook

from ai36_pdf.llm_batch import _digest
from ai36_pdf.mapping import map_structured_facts
from ai36_pdf.semantic_mapping import apply_semantic_mapping
from ai36_pdf.template import export_workbook
from test_delivery_review_equipment import SHEET, _build


@pytest.mark.parametrize('reverse', [False, True])
@pytest.mark.parametrize(('case', 'expected'), [
    ('neighbor', [('ВЩУ поз. A1', None), (None, 7)]),
    ('both', [('ВЩУ поз. A1', 1), ('ВЩУ поз. B2', 7)]),
    ('wrong_owner', [('ВЩУ поз. A1', None)]),
    ('ambiguous', [('ВЩУ поз. A1', None)]),
    ('unbound', [('ВЩУ поз. A1', None)]),
    ('linked', [('ВЩУ поз. A1', 7)]),
])
def test_cabinet_count_owner_in_workbook(tmp_path, case, expected, reverse):
    doc, facts, bindings, review, profile, artifact = _build(
        [('ВЩУ поз. A1', '№1')], supports=('№1',), support_rows=(9,))
    blocks = doc['pages'][0]['native_text']['blocks']
    mark, = artifact['items']
    def quantity(value, ref=1, label='ВЩУ'):
        return dict(mark, entity_label=label, field_key='equipment.quantity', raw_value=str(value),
                    normalized_value=str(value), unit='шт', normalization='numeric',
                    evidence_refs=[f'p1:native_text:{ref}'])
    second = {'ambiguous': '7', 'unbound': '1'}.get(case, '7')
    first = '7' if case == 'ambiguous' else '1'
    blocks[1]['text'] = f'Опора №1. Монтаж ВЩУ поз. A1: {first} шт. Монтаж ВЩУ поз. B2: {second} шт.'
    if case == 'unbound':
        blocks[1]['text'] += ' На складе осталось 7 шт.'
    elif case == 'linked':
        blocks[1]['text'] = 'Опора №1. Маркировка ВЩУ поз. A1.'
        blocks.append(dict(text='Опора №1. Монтаж ВЩУ поз. A1: 7 шт.', bbox_pt=[10, 240, 300, 260]))
        artifact['items'].append(dict(mark, evidence_refs=['p1:native_text:2']))
    if case == 'both':
        artifact['items'] += [quantity(1), dict(mark, entity_label='ВЩУ поз. B2',
            raw_value='ВЩУ поз. B2', normalized_value='ВЩУ поз. B2')]
    artifact['items'].append(quantity(7, 2 if case == 'linked' else 1,
                                      'ВЩУ поз. A1' if case == 'wrong_owner' else 'ВЩУ'))
    artifact['extracted_sha256'] = _digest(doc)
    template_dir = Path(__file__).resolve().parents[1] / 'artifacts/templates'

    profile = json.loads((template_dir / 'canonical_template_profile.v10.json').read_text())
    artifact.update(profile_sha256=_digest(profile), profile_id=profile['profile_id'])
    if reverse:
        artifact['items'].reverse()

    out, plan, report = apply_semantic_mapping(doc, facts, bindings, review, profile, artifact)
    entities = {e['entity_id']: e for e in out['entities'] if e['entity_type'] == 'equipment'}
    assert all(e['parent_entity_id'] == 'support:1' for e in entities.values())
    writes = map_structured_facts(out, profile, bindings=plan['bindings'],
                                  row_entities=plan['row_entities'])['writes']
    workbook_path = tmp_path / 'cabinet.xlsx'
    export_workbook(template_dir / 'canonical_blank.v10.xlsx', workbook_path, profile, writes=writes)
    book = load_workbook(workbook_path, data_only=True)
    sheet = book[SHEET]
    rows = sorted(row['row'] for row in report['rows'] if row['entity_id'] in entities)
    assert [(sheet[f'P{row}'].value, sheet[f'Q{row}'].value) for row in rows] == expected
    assert all(sheet[f'Q{row}'].data_type == 'n' for row in rows if sheet[f'Q{row}'].value is not None)
    book.close()
    if case in ('ambiguous', 'wrong_owner', 'unbound'):
        assert any(r['item']['raw_value'] == '7' and r['reason'].startswith('equipment_identity_')
                   for r in report['semantic_mapping']['rejected_items'])
    if case == 'linked':
        fact, = [f for f in out['facts'] if f['field_key'] == 'equipment.mark']
        assert {p['config']['evidence_id'] for p in fact['provenance']} == {
            'p1:native_text:1', 'p1:native_text:2'}
