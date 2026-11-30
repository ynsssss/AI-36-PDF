"""Opt-in offline public regression against the saved 7161382 v5 inputs."""
import json
import os
from pathlib import Path
import subprocess
import sys

from openpyxl import load_workbook
import pytest

from ai36_pdf.semantic_mapping import _paired_equipment_rows


def test_paired_equipment_quantity_keeps_both_literals_in_the_cited_row():
    paired = {'page': 26, 'evidence_source': 'ocr', 'block_indices': [1, 2],
              'unit_raw': 'шт./компл.', 'quantity_evidence': [{'raw_text': '5/1', 'block_index': 2}]}
    scalar = {'page': 26, 'evidence_source': 'ocr', 'block_indices': [3, 4],
              'description_raw': 'ОСТ 600/50', 'unit_raw': 'шт.',
              'quantity_evidence': [{'raw_text': '6', 'block_index': 4}]}
    rows = [paired, scalar]
    result, = _paired_equipment_rows({'source_page': 26, 'evidence_refs': ['p26:ocr:1']}, rows, 'a' * 64)
    assert result['quantity_readings'][0]['components_raw'] == ['5', '1']
    assert result['unit_components_raw'] == ['шт.', 'компл.']
    for unrelated_ref in ('p26:ocr:3', 'p26:native_text:1'):
        assert not _paired_equipment_rows({'source_page': 26, 'evidence_refs': [unrelated_ref]}, rows, 'a' * 64)


def test_public_7161382_preserves_paired_equipment_quantity(tmp_path):
    inputs = os.environ.get('AI36_7161382_INPUT_ROOT', '')
    if not inputs:
        pytest.skip('set AI36_7161382_INPUT_ROOT to the saved input repository')
    a = Path(inputs).resolve() / 'artifacts'
    batch = a / 'deliveries/batch5_20261103.v1/incoming/7161382'
    evaluation = a / 'evaluation/blind5.v1'
    saved = evaluation / 'runs/7161382'
    out = Path(os.environ.get('AI36_7161382_OUTPUT', tmp_path / 'replay')).resolve()
    argv = ['run', '--replay-llm', '--no-numeric-check', '--no-review-workbook', '--pdf-only',
            '--sheet', 'ВЛ-0,4кВ', '--output', str(out)]
    for option, path in {
        'pdf': batch / 'source.pdf',
        'ocr-cache': evaluation / 'ocr/7161382/extracted_document.json',
        'profile': a / 'templates/canonical_template_profile.v10.json',
        'template': a / 'templates/canonical_blank.v10.xlsx',
        'metadata': batch / 'project_metadata.json',
        'discovery': saved / 'object_discovery.json',
        'engineering-semantics': saved / 'engineering_semantics.json',
        'llm-suggestions': saved / 'llm_suggestions.json',
        'semantic-mapping': a / 'evaluation/semantic-portability-verified.v1/7161382.semantic-prefix.rebuilt.json',
    }.items():
        assert path.is_file(), path
        argv.extend([f'--{option}', str(path)])
    assert not out.exists()
    runner = '''import sys

def offline(event, args):
    if event in {'socket.connect', 'socket.getaddrinfo'}:
        raise RuntimeError('offline replay')

sys.addaudithook(offline)
from ai36_pdf.cli import main
sys.exit(main(sys.argv[1:]))
'''
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run([sys.executable, '-c', runner, *argv], cwd=root,
                            env={**os.environ, 'PYTHONPATH': str(root / 'src'),
                                 'PYTHON_DOTENV_DISABLED': '1'}, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
    trace = json.loads((out / 'filled.mapping_trace.json').read_text())['entries']
    marks = {entry['value']: entry for entry in trace if entry['field_key'] == 'equipment.mark'}
    surge = marks['ОСТ 600/50']
    cabinet = marks['НКУ-ЩУ-3-4']
    assert not any(e['field_key'] == 'equipment.quantity' and e['entity_id'] == surge['entity_id'] for e in trace)
    counts = {e['entity_id']: e for e in trace if e['field_key'] == 'equipment.quantity'}
    book = load_workbook(out / 'filled.xlsx')
    sheet = book[surge['sheet']]
    try:
        assert sheet.cell(row=surge['row'], column=16).value == 'ОСТ 600/50'
        assert sheet[f"Q{surge['row']}"].value is None
        control = sheet.cell(row=counts[cabinet['entity_id']]['row'], column=17)
        assert (control.value, control.data_type) == (1, 'n')
    finally:
        book.close()
    review = json.loads((out / 'filled.review.json').read_text())
    blocked, = [r for r in review['semantic_mapping']['rejected_items']
                if r['reason'] == 'equipment_paired_quantity_requires_interpretation']
    pair, = blocked['paired_quantities']
    assert pair['page'] == 26
    assert pair['position_raw'] == '5'
    assert pair['quantity_readings'][0]['raw_text'] == '3/1'
    assert pair['quantity_readings'][0]['components_raw'] == ['3', '1']
    assert pair['unit_raw'] == 'шт / КОМПЛ'
    assert pair['unit_components_raw'] == ['шт', 'КОМПЛ']
    assert set(pair['evidence_refs']) == {f'p26:ocr:{i}' for i in range(23, 28)}
    assert json.loads((out / 'filled.validation_report.json').read_text())['template_integrity'] == 'passed'
