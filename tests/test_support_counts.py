"""Counts require an enumerated inventory, not a singular noun or pole count."""
from copy import deepcopy

from ai36_pdf.support_counts import enumerated_support_counts


def fixture():
    labels = {str(n): [('П11', {'page': p}, {'text': f'№{n} П11', 'bbox_px': [n*100, 0, n*100+50, 20]})
                       for p in (29, 31)] for n in (1, 2)}
    rows = [{'page': 30, 'description_raw': 'Установка опор ВЛ-0,4кВ -одностоечных на базе СВ95 (П11)',
             'status': 'readable', 'quantity_raw': '2', 'unit_raw': 'wm',
             'quantity_evidence': [{'raw_text': '2'}], 'block_indices': [13, 14, 15, 16]}]
    return labels, rows


def test_duplicate_plans_are_not_extra_supports_or_allocated_totals():
    labels, rows = fixture()
    labels['1'].append(deepcopy(labels['1'][0]))
    result = enumerated_support_counts(labels, rows)
    assert set(result) == {'support:plan:1', 'support:plan:2'}
    assert all(r['value'] == 1 for r in result.values())
    assert rows[0]['unit_raw'] == 'wm'  # no silent OCR-unit conversion
    assert result['support:plan:1']['raw']['aggregate_unit_raw'] == ['wm']


def test_unreconciled_or_incomplete_enumeration_is_not_a_count():
    for change in ('aggregate', 'missing_plan', 'different_ids', 'two_positions', 'conflict', 'metres'):
        labels, rows = fixture()
        if change == 'aggregate': rows[0]['quantity_raw'] = '3'
        if change == 'missing_plan': labels['2'].pop()
        if change == 'different_ids': labels['3'] = [labels['2'].pop()]
        if change == 'two_positions':
            extra = deepcopy(labels['1'][0]); extra[2]['bbox_px'][0] += 20; labels['1'].append(extra)
        if change == 'conflict': rows[0]['status'] = 'conflicting_ocr_quantity'
        if change == 'metres': rows[0]['unit_raw'] = 'м'
        assert not enumerated_support_counts(labels, rows), change


def test_noun_or_aggregate_alone_does_not_establish_local_quantity():
    _, rows = fixture()
    assert not enumerated_support_counts({}, rows)
    labels, _ = fixture()
    assert not enumerated_support_counts(labels, [])
