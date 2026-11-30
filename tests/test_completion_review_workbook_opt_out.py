"""Public CLI contract: optional suppression of the auxiliary review workbook."""
import json
from pathlib import Path

import pytest

from ai36_pdf.cli import build_parser, main
from ai36_pdf.template import derive_blank_template

ROOT = Path(__file__).resolve().parents[1]
EXTRACTED = ROOT / 'artifacts/aisks/havan/full_ocr/extracted_document.json'
METADATA = ROOT / 'artifacts/aisks/havan/project_metadata.json'
PROFILE = ROOT / 'artifacts/templates/canonical_template_profile.v6.json'
TEMPLATE = ROOT / 'artifacts/templates/canonical_blank.v6.xlsx'
SHEET = 'ВЛ-0,4кВ'
NOTES_EXTRACTED = ROOT / 'artifacts/aisks/ilyin_pd7117118.v1/full_ocr/extracted_document.json'
NOTES_METADATA = ROOT / 'artifacts/aisks/ilyin_pd7117118.v1/project_metadata.json'
NOTES_DISCOVERY = ROOT / 'tests/fixtures/stage_c/ilyin_discovery.json'
NOTES_CORRECTIONS = ROOT / 'tests/fixtures/stage_c/visual_corrections.json'
NOTES_PROFILE = ROOT / 'artifacts/templates/canonical_template_profile.v7.json'


def _requires_fixtures():
    missing = [path for path in (EXTRACTED, METADATA, PROFILE, TEMPLATE) if not path.exists()]
    if missing:
        pytest.skip(f'local Havan completion fixture unavailable: {missing}')


def _args(output):
    return ['complete', str(EXTRACTED), '--metadata', str(METADATA),
            '--profile', str(PROFILE), '--template', str(TEMPLATE),
            '--sheet', SHEET, '--output', str(output)]


def test_no_review_workbook_flag_is_opt_in_and_defaults_to_writing():
    args = build_parser().parse_args(_args('filled.xlsx'))
    assert args.no_review_workbook is False
    args = build_parser().parse_args(_args('filled.xlsx') + ['--no-review-workbook'])
    assert args.no_review_workbook is True


def test_public_complete_can_skip_review_workbook_without_losing_sidecars(tmp_path):
    _requires_fixtures()
    output = tmp_path / 'filled.xlsx'
    assert main(_args(output) + ['--no-review-workbook']) == 0

    assert output.is_file()
    assert not output.with_suffix('.review.xlsx').exists()
    review = json.loads(output.with_suffix('.review.json').read_text())
    validation = json.loads(output.with_suffix('.validation_report.json').read_text())
    verification = json.loads(output.with_suffix('.verification.json').read_text())
    assert review['output_workbook']['path'] == str(output.resolve())
    assert isinstance(validation['review_issues'], list)
    assert review['output_workbook']['sha256'] == verification['output_workbook']['sha256']
    assert validation['template_integrity'] == 'passed'
    assert verification['template_integrity'] == 'passed'
    assert output.with_suffix('.questions.md').is_file()
    assert output.with_suffix('.facts.json').is_file()
    assert output.with_suffix('.bindings.json').is_file()
    assert output.with_suffix('.mapping_trace.json').is_file()
    assert 'filled.review.xlsx' not in verification['sidecar_sha256']
    assert set(verification['sidecar_sha256']) == {
        'filled.facts.json', 'filled.bindings.json', 'filled.review.json',
        'filled.mapping_trace.json', 'filled.validation_report.json',
        'filled.questions.md'}


def test_no_review_workbook_keeps_review_notes_and_validation(tmp_path):
    missing = [path for path in (NOTES_EXTRACTED, NOTES_METADATA, NOTES_DISCOVERY,
                                 NOTES_CORRECTIONS, NOTES_PROFILE) if not path.exists()]
    if missing:
        pytest.skip(f'local Notes completion fixture unavailable: {missing}')
    old = json.loads(NOTES_PROFILE.read_text())
    blank = tmp_path / 'notes-blank.xlsx'
    profile = derive_blank_template(ROOT / 'artifacts/templates/canonical_blank.v7.xlsx', blank,
        template_id='notes-opt-out-v8', notes_sheets=[SHEET], parent_profile=old,
        body_start_rows={name: value['body_start_row'] for name, value in old['sheets'].items()})
    profile_path = tmp_path / 'notes-profile.json'
    profile_path.write_text(json.dumps(profile, ensure_ascii=False))
    output = tmp_path / 'notes-filled.xlsx'
    assert main([
        'complete', str(NOTES_EXTRACTED), '--metadata', str(NOTES_METADATA),
        '--discovery', str(NOTES_DISCOVERY), '--visual-corrections', str(NOTES_CORRECTIONS),
        '--template', str(blank), '--profile', str(profile_path), '--sheet', SHEET,
        '--pdf-only', '--require-notes', '--no-review-workbook', '--output', str(output)]) == 0
    assert output.is_file()
    assert not output.with_suffix('.review.xlsx').exists()
    review = json.loads(output.with_suffix('.review.json').read_text())
    validation = json.loads(output.with_suffix('.validation_report.json').read_text())
    assert review['notes'] and review['notes_coverage']
    assert {note['note_id'] for note in review['notes']} == {
        note['note_id'] for note in review['notes_coverage']}
    assert validation['template_integrity'] == 'passed'
