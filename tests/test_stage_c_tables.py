"""Real bounded OCR regression; native cases below are synthetic contracts."""
import copy
import json
from pathlib import Path

from ai36_pdf.logical_engineering_rows import reconstruct_engineering_rows

ROOT = Path(__file__).resolve().parents[1]


def test_synthetic_native_contract_retains_pt_indices_without_ocr_aliases():
    texts = [('Ведомость объемов работ', [50, 10, 200, 20]),
             ('№', [10, 30, 20, 40]), ('Наименование', [50, 30, 160, 40]),
             ('Кол.', [200, 30, 220, 40]), ('Ед. изм.', [250, 30, 280, 40]),
             ('Масса', [300, 30, 330, 40]),
             ('1', [10, 60, 20, 70]), ('Провод 3x50', [50, 60, 150, 70]),
             ('2/4,0', [200, 60, 220, 70]), ('шт./м3', [250, 60, 280, 70]),
             ('99', [300, 60, 320, 70])]
    data = {'pages': [{'page': 1, 'render': {'dpi': 144}, 'native_text': {
        'blocks': [{'text': t, 'bbox_pt': b} for t, b in texts]}}]}
    rows = reconstruct_engineering_rows(data)['rows']
    assert len(rows) == 1
    row = rows[0]
    assert row['quantity_evidence'][0]['raw_text'] == '2/4,0'
    assert row['quantity_raw'] is None
    assert row['position_raw'] == '1'
    assert row['unit_raw'] == 'шт./м3'
    assert row['description_raw'] == 'Провод 3x50'
    assert row['block_indices'] == []
    assert row['native_block_indices'] == [6, 7, 8, 9, 10]
    assert row['evidence_source'] == 'native_text'
    evidence = row['quantity_evidence'][0]
    assert evidence['block_index'] is None
    assert evidence['native_block_index'] == 8
    assert evidence['bbox_pt'] == [200, 60, 220, 70]
    assert evidence['bbox_px'] == [400, 120, 440, 140]
    assert row['coordinate_transform'] == {'from': 'pt', 'to': 'px', 'scale': 2.0}



def test_real_ilyin_quantity_before_unit_with_bound_header_readings():
    data = json.loads((ROOT / 'tests/fixtures/stage_c/ilyin_page26.json').read_text())
    data['pages'][0]['render']['path'] = str(ROOT / 'tests/fixtures/stage_c/page_0026_200dpi.png')
    original = copy.deepcopy(data)
    corrections = json.loads((ROOT / 'tests/fixtures/stage_c/visual_corrections.json').read_text())['corrections']
    result = reconstruct_engineering_rows(data, visual_corrections=corrections)
    rows = result['rows']
    assert len(rows) == 10
    assert [r['quantity_evidence'][0]['raw_text'] for r in rows] == data['provenance']['expected_quantity_literals']
    assert [r['description_raw'] for r in rows] == [data['pages'][0]['ocr']['blocks'][i]['text'] for i in [15, 19, 24, 28, 33, 38, 43, 48, 53, 58]]
    assert [r['unit_raw'] for r in rows] == ['wm./M3', 'wm.', 'wm.', 'м', 'wm.', 'wm.', 'шт/м.', 'wm.', 'прис.', 'wm.']
    assert [r['position_raw'] for r in rows] == ['1', '2', '3', '4', '5', '6', '7', 'В', '9', '10']
    assert all(r['item_kind'] == 'work_row' for r in rows)
    assert rows[0]['unit_raw'] == 'wm./M3'
    assert rows[0]['quantity_raw'] is None
    assert rows[0]['status'] == rows[6]['status'] == 'ambiguous'
    assert rows[7]['status'] == 'ambiguous'  # OCR position В, not silently repaired to 8
    assert rows[3]['quantity_raw'] == '108'
    assert rows[3]['unit_raw'] == 'м'
    assert rows[7]['position_raw'] == 'В'
    assert data == original
    wrong = copy.deepcopy(data)
    wrong['document']['sha256'] = '0' * 64
    assert not reconstruct_engineering_rows(wrong, visual_corrections=corrections)['rows']
