"""Physical writes must not hide unresolved nested engineering items."""
import json

from ai36_pdf.cell_coverage import explain_cell_coverage


def coverage(value, field='support.other_materials'):
    fact = {'fact_id': 'f1', 'field_key': field, 'entity_id': 'support:plan:2',
            'status': 'present', 'normalized_value': value}
    return explain_cell_coverage(
        {'facts': [fact]}, {'row_entities': {'sheet': {'7': 'support:plan:2'}}},
        {'sheet': 'sheet', 'rows': [{'row': 7, 'entity_id': 'support:plan:2'}]},
        {'sheets': {'sheet': {'header_paths': {'AV': 'Прочее'}}}},
        {'writes': [{'sheet': 'sheet', 'cell': 'AV7', 'fact_id': 'f1'}]},
    )[0]


def test_written_other_materials_exposes_unresolved_item_indices():
    result = coverage(json.dumps({'items': [
        {'mark_raw': 'PA25', 'quantity': 1, 'unit': 'шт'},
        {'mark_raw': 'Щит', 'quantity': None, 'unit': None,
         'status': 'quantity_review_required'},
    ]}))
    assert result['status'] == 'written'
    assert result['resolution_status'] == 'partial'
    assert result['unresolved_item_indices'] == [1]


def test_fully_resolved_written_materials_are_complete():
    result = coverage(json.dumps({'items': [
        {'mark_raw': 'PA25', 'quantity': 1, 'unit': 'шт'},
    ]}))
    assert result['resolution_status'] == 'complete'
    assert result['unresolved_item_indices'] == []


def test_written_non_material_text_is_not_parsed_as_material_json():
    result = coverage('plain value', field='support.pole_mark')
    assert result['resolution_status'] == 'complete'


def test_malformed_material_payload_is_not_complete():
    result = coverage('[]')
    assert result['resolution_status'] == 'unresolved'
