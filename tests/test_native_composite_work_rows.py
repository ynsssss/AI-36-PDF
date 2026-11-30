"""Native composite work schedules: no invented cell geometry or parents."""
import copy
import json
from pathlib import Path

import pytest

from ai36_pdf.logical_engineering_rows import reconstruct_engineering_rows


HEADER = '№ п/п\nНаименование вида работ\nЕд.\nизм.\nКол.\nПриме\nчание\n'


def document(text='1\n Монтаж шкафа ВЩУ на Ж/Б опоре ВЛ\nшт\n1\n', header=HEADER):
    return {'pages': [{'page': 1, 'render': {'dpi': 144}, 'native_text': {'blocks': [
        {'text': 'Ведомость объемов работ', 'bbox_pt': [50, 10, 250, 25]},
        {'text': header, 'bbox_pt': [10, 30, 300, 60]},
        {'text': text, 'bbox_pt': [10, 70, 280, 85]},
    ]}}]}


def test_grounded_composite_no_parent_or_split_boxes():
    source = document()
    original = copy.deepcopy(source)
    row, = reconstruct_engineering_rows(source)['rows']
    assert source == original
    assert row['scope'] == 'project_total'
    assert row['parent_reference'] is None
    assert row['item_kind'] == 'work_row'
    assert row['status'] == 'readable'
    assert row['quantity_raw'] == '1'
    assert row['native_block_indices'] == [2]
    assert row['block_indices'] == []
    assert row['bbox_pt'] == [10, 70, 280, 85]
    assert row['bbox_px'] == [20, 140, 560, 170]
    assert row['coordinate_transform'] == {'from': 'pt', 'to': 'px', 'scale': 2}
    assert row['source_blocks'][0]['raw_text'] == source['pages'][0]['native_text']['blocks'][2]['text']
    offsets = row['composite_proof']['source_text_offsets']['quantity']
    assert row['raw_text'][slice(*offsets)] == '1'
    assert 'bbox_px' not in row['quantity_evidence'][0]


@pytest.mark.parametrize('tail', ['шт\n1\n1', 'шт\n1,5', 'шт\n0', 'шт\n-1', 'шт\n1/2', 'шт\n1 2', 'шт\n', 'неизв\n1', 'шт\nNaN'])
def test_malformed_or_missing_quantity_retains_diagnostic(tail):
    result = reconstruct_engineering_rows(document('1\nМонтаж шкафа\n' + tail))
    assert not result['rows']
    assert any(issue['native_block_indices'] == [2] for issue in result['issues'])


def test_fractional_dimensional_multiline_description():
    row, = reconstruct_engineering_rows(document('2\nПрокладка провода\nпо Ж/Б опоре\nм\n0,5'))['rows']
    assert row['quantity_raw'] == '0,5'
    assert row['description_raw'] == 'Прокладка провода по Ж/Б опоре'


@pytest.mark.parametrize('header', [HEADER + 'Масса\n', HEADER.replace('Кол.', 'Число'), HEADER.replace('Ед.\nизм.', 'Размер')])
def test_unknown_or_missing_headers_not_silently_accepted(header):
    result = reconstruct_engineering_rows(document(header=header))
    assert not any(row.get('composite_proof') for row in result['rows'])
    assert result['issues']


def test_title_required_and_no_singular_count_inference():
    source = document('1\nМонтаж шкафа\nшт\n')
    assert not reconstruct_engineering_rows(source)['rows']
    source['pages'][0]['native_text']['blocks'][0]['text'] = 'Спецификация'
    assert not any(row.get('composite_proof') for row in reconstruct_engineering_rows(source)['rows'])


def test_repeated_work_tables_do_not_duplicate_or_borrow_rows():
    source = document()
    blocks = source['pages'][0]['native_text']['blocks']
    blocks.extend([
        {'text': 'Ведомость объемов работ', 'bbox_pt': [50, 110, 250, 125]},
        {'text': HEADER, 'bbox_pt': [10, 130, 300, 160]},
        {'text': '1\nМонтаж другого шкафа\nшт\n2', 'bbox_pt': [10, 170, 280, 185]},
    ])
    rows = reconstruct_engineering_rows(source)['rows']
    assert [row['native_block_indices'] for row in rows] == [[2], [5]]


def test_footer_work_title_uses_unique_header_band():
    blocks = [
        {'text': 'Ведомость объемов работ', 'bbox_px': [100, 500, 400, 520]},
        {'text': '№', 'bbox_px': [10, 20, 20, 35]},
        {'text': 'Наименование', 'bbox_px': [40, 20, 180, 35]},
        {'text': 'Ед.', 'bbox_px': [210, 20, 235, 35]},
        {'text': 'Кол.', 'bbox_px': [270, 20, 300, 35]},
        {'text': '1', 'bbox_px': [10, 60, 20, 75]},
        {'text': 'Строительная длина', 'bbox_px': [40, 60, 180, 75]},
        {'text': 'м', 'bbox_px': [210, 60, 235, 75]},
        {'text': '122', 'bbox_px': [270, 60, 300, 75]},
    ]
    result = reconstruct_engineering_rows({'pages': [{'page': 1, 'ocr': {'blocks': blocks}}]})
    assert len(result['rows']) == 1
    assert result['rows'][0]['description_raw'] == 'Строительная длина'
    assert result['rows'][0]['quantity_raw'] == '122'
    assert result['rows'][0]['parent_reference'] is None


def test_visual_numeric_disagreement_is_retained_not_silently_corrected(tmp_path):
    import hashlib
    render = tmp_path / 'render.png'
    render.write_bytes(b'source-bound test render identity')
    blocks = [
        {'text': 'Ведомость объемов работ', 'bbox_px': [10, 10, 300, 25]},
        {'text': '№', 'bbox_px': [10, 40, 20, 55]},
        {'text': 'Наименование', 'bbox_px': [40, 40, 180, 55]},
        {'text': 'Ед.', 'bbox_px': [210, 40, 235, 55]},
        {'text': 'Кол.', 'bbox_px': [270, 40, 300, 55]},
        {'text': '1', 'bbox_px': [10, 80, 20, 95]},
        {'text': 'Монтаж анкерных опор', 'bbox_px': [40, 80, 180, 95]},
        {'text': 'wm', 'bbox_px': [210, 80, 235, 95]},
        {'text': '5', 'bbox_px': [270, 80, 300, 95]},
    ]
    source = {'document': {'sha256': 'a' * 64}, 'pages': [{'page': 1,
        'render': {'dpi': 200, 'path': str(render)}, 'ocr': {'blocks': blocks}}]}
    correction = {'document_sha256': 'a' * 64, 'page': 1, 'field_key': 'logical_table.quantity',
        'raw_text': '5', 'bbox_px': blocks[-1]['bbox_px'], 'dpi': 200,
        'render_sha256': hashlib.sha256(render.read_bytes()).hexdigest(), 'normalized_value': '3'}
    row, = reconstruct_engineering_rows(source, visual_corrections=[correction])['rows']
    assert row['status'] == 'conflicting_ocr_quantity'
    assert row['quantity_raw'] == '5'
    assert row['unit_raw'] == 'wm'
    assert row['quantity_evidence'][0]['prior_readings'][0]['raw_text'] == '3'
    correction['render_sha256'] = '0' * 64
    assert reconstruct_engineering_rows(source, visual_corrections=[correction])['rows'][0]['status'] == 'readable'


FIXTURES = Path(__file__).resolve().parents[1] / 'artifacts/deliveries/batch5_20261103.v1/runs_tesseract.v1'


@pytest.mark.parametrize('doc,count,page,block', [('7161382', 11, 37, 4), ('7161522', 0, None, None), ('7161756', 11, 49, 4), ('7161839', 20, 58, 8), ('7162127', 9, 39, 4)])
def test_saved_batch_extraction(doc, count, page, block):
    path = FIXTURES / doc / 'prepared_document.json'
    if not path.is_file():
        pytest.skip(f'Optional saved native extraction: {path}')
    source = json.loads(path.read_text())
    result = reconstruct_engineering_rows(source)
    work_rows = [row for row in result['rows'] if row['item_kind'] == 'work_row' and row.get('evidence_source') == 'native_text']
    assert len(work_rows) == count
    assert result['issues']  # Unsupported tables and unparsed blocks remain visible.
    if count:
        row = next(row for row in result['rows'] if row['page'] == page and row['native_block_indices'] == [block])
        assert row['quantity_raw'] == '1'
        assert row['unit_raw'] == 'шт'
        assert row['parent_reference'] is None
        assert row['scope'] == 'project_total'
        assert row['source_blocks'][0]['raw_text'] == next(p for p in source['pages'] if p['page'] == page)['native_text']['blocks'][block]['text']
    if doc == '7161756':
        assert [(row['native_block_indices'], row['unit_raw'], row['quantity_raw']) for row in work_rows[:4]] == [([4], 'шт', '1'), ([5], 'м', '5,5'), ([6], 'м', '1,5'), ([7], 'шт', '4')]
