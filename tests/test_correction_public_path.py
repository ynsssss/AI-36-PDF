"""Real saved-extraction replay, not a provider invocation."""
import json
from pathlib import Path

import pytest

from ai36_pdf.cli import main
from fixture_gate import missing

ROOT = Path(__file__).resolve().parents[1]

pytestmark = pytest.mark.skipif(
    missing('artifacts/aisks/ilyin_pd7117118.v1/full_ocr/extracted_document.json'),
    reason='local customer artifact unavailable')


def test_public_complete_applies_explicit_header_readings(tmp_path):
    output = tmp_path / 'filled.xlsx'
    args = ['complete', str(ROOT/'artifacts/aisks/ilyin_pd7117118.v1/full_ocr/extracted_document.json'),
            '--metadata', str(ROOT/'artifacts/aisks/ilyin_pd7117118.v1/project_metadata.json'),
            '--profile', str(ROOT/'artifacts/templates/canonical_template_profile.v7.json'),
            '--template', str(ROOT/'artifacts/templates/canonical_blank.v7.xlsx'),
            '--discovery', str(ROOT/'tests/fixtures/stage_c/ilyin_discovery.json'),
            '--sheet', 'ВЛ-0,4кВ', '--pdf-only', '--output', str(output),
            '--visual-corrections', str(ROOT/'tests/fixtures/stage_c/visual_corrections.json')]
    assert main(args) == 0
    review = json.loads(output.with_suffix('.review.json').read_text())
    assert len([r for r in review['logical_engineering_rows'] if r['page'] == 26]) == 10
    assert len(review['engineering_dispositions']) >= 10
    assert review['explicit_visual_corrections']['sha256']
    assert output.is_file()
