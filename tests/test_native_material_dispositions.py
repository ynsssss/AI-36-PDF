"""Native row resolution must retain its namespace and exact material identity."""
from ai36_pdf.engineering_items import engineering_dispositions


def test_native_row_locator_is_preserved_and_unrelated_relation_does_not_assign_parent():
    row = {'page': 48, 'block_indices': [], 'native_block_indices': [8],
           'evidence_source': 'native_text', 'bbox_px': [10, 20, 100, 40],
           'mark_raw': 'F207', 'quantity_raw': '0,16', 'unit_raw': 'шт',
           'scope': 'support_type', 'item_kind': 'specification_row', 'status': 'ambiguous'}
    review = {'engineering_items': [row], 'logical_engineering_rows': [row],
              'material_relations': [{'entity_id': 'support:one', 'mark': 'NC 20.1',
                 'evidence': [{'page': 48, 'block_indices': [], 'native_block_indices': [7],
                               'evidence_source': 'native_text'}]}]}
    result = engineering_dispositions({'document': {'sha256': 'a' * 64}, 'facts': []}, review, {'writes': []})[0]
    assert result['parent_entity_id'] is None
    assert result['evidence_refs'][0]['native_block_indices'] == [8]
    assert result['logical_row_refs'][0]['native_block_indices'] == [8]


def test_real_exported_standard_material_is_written_not_type_reference(tmp_path):
    import json
    import pytest
    from ai36_pdf.cli import main
    from test_standard_applications import REAL
    if REAL is None:
        pytest.skip('optional saved original extraction unavailable')
    output = tmp_path / 'filled.xlsx'
    assert main(['complete', str(REAL['run'] / 'prepared_document.json'),
                 '--metadata', str(REAL['metadata']), '--profile', str(REAL['profile']),
                 '--template', str(REAL['blank']), '--sheet', 'ВЛ-0,4кВ',
                 '--discovery', str(REAL['run'] / 'object_discovery.json'),
                 '--standard-applications', str(REAL['evidence']),
                 '--pdf-only', '--require-notes', '--no-review-workbook',
                 '--output', str(output)]) == 0
    review = json.loads(output.with_suffix('.review.json').read_text())
    dispositions = [d for d in review['engineering_dispositions']
                    if d['page'] == 48 and d['interpreted']['mark_raw'] == 'NC 20.1']
    assert len(dispositions) == 1
    assert dispositions[0]['disposition'] == 'written'
    assert dispositions[0]['physical_writes']
    unresolved = [d for d in review['engineering_dispositions']
                  if d['page'] == 48 and d['interpreted']['mark_raw'] == 'F207']
    assert unresolved and unresolved[0]['disposition'] != 'written'
    assert unresolved[0]['parent_entity_id'] is None
    assert not any(n['raw_text'].startswith('Исходный текст недоступен')
                   and n['source_position'].get('page') == 48 for n in review['notes'])
