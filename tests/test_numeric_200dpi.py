"""200dpi batch render support; subprocess responses below are test fakes."""
import copy
import subprocess
from unittest.mock import patch

import pytest
from PIL import Image, ImageDraw

from ai36_pdf.numeric_cell_ocr import verify_numeric_cells


def test_ocr_consensus_cannot_override_conflicting_source_review():
    from ai36_pdf.numeric_cell_ocr import annotate_numeric_rows
    rows = [{'page': 1, 'status': 'conflicting_ocr_quantity', 'quantity_raw': '5', 'unit_raw': 'wm',
        'quantity_evidence': [{'raw_text': '5', 'bbox_px': [1, 2, 3, 4],
            'prior_readings': [{'raw_text': '3', 'bbox_px': [1, 2, 3, 4]}],
            'source_review_readings': [{'normalized_value': '3'}]}]}]
    reports = [{'page': 1, 'bbox_px': [1, 2, 3, 4], 'selected_value': '5'}]
    row, = annotate_numeric_rows(rows, reports)
    assert row['status'] == 'conflicting_ocr_quantity'
    assert 'verified_quantity_raw' not in row
    assert row['quantity_evidence'][0]['ocr_consensus_value'] == '5'
    assert row['quantity_evidence'][0]['verification_status'] == 'source_review_disagreement'
    from ai36_pdf.notes import collect_notes
    row.update(raw_text='Монтаж анкерных опор', block_indices=[3])
    notes = collect_notes({'document': {'sha256': 'a' * 64}}, {'facts': []},
                          {'logical_engineering_rows': [row]}, {})
    assert 'Чтение исходного изображения: 3' in notes[0]['raw_text']
    assert 'Исходное OCR-чтение: 5' in notes[0]['raw_text']
    reports[0]['selected_value'] = '3'
    row, = annotate_numeric_rows(rows, reports)
    assert row['status'] == 'numeric_consensus_verified'
    assert row['verified_quantity_raw'] == '3'
    assert row['quantity_raw'] == '5'


def test_200dpi_numeric_checkpoint_preserves_raw_and_replays(tmp_path):
    source = tmp_path / 'source.png'
    image = Image.new('RGB', (120, 80), 'white')
    ImageDraw.Draw(image).text((45, 30), '3', fill='black')
    image.save(source)
    extracted = {'document': {'sha256': 'a' * 64}, 'pages': [{'page': 1,
        'render': {'dpi': 200, 'path': str(source)}}]}
    rows = [{'page': 1, 'quantity_evidence': [{'raw_text': '5', 'bbox_px': [40, 25, 65, 50],
        'prior_readings': [{'raw_text': '3', 'bbox_px': [40, 25, 65, 50]}]}]}]
    before = copy.deepcopy((extracted, rows))

    def fake_run(command, **kwargs):
        return subprocess.CompletedProcess(command, 0, 'tesseract-test\n' if '--version' in command else '3\n', '')

    with patch('ai36_pdf.numeric_cell_ocr.subprocess.run', side_effect=fake_run):
        reports = verify_numeric_cells(extracted, rows, output_dir=tmp_path / 'checkpoints')
    assert reports[0]['selected_value'] == '3'
    assert all(a['identity']['render_dpi'] == 200 for a in reports[0]['attempts'])
    assert (extracted, rows) == before
    with patch('ai36_pdf.numeric_cell_ocr.subprocess.run', side_effect=fake_run) as runner:
        assert verify_numeric_cells(extracted, rows, output_dir=tmp_path / 'checkpoints') == reports
        assert runner.call_count == 1  # Version only; successful OCR checkpoints reused.
    extracted['pages'][0]['render']['dpi'] = True
    with patch('ai36_pdf.numeric_cell_ocr.subprocess.run', side_effect=fake_run), pytest.raises(ValueError):
        verify_numeric_cells(extracted, rows, output_dir=tmp_path / 'other')
