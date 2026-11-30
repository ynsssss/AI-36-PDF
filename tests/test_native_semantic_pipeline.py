"""Public pipeline integration with a fake provider, not a live LLM test."""
import contextlib
import io
import json
from pathlib import Path
from unittest.mock import patch

import pytest

from ai36_pdf.cli import build_parser
from ai36_pdf.openrouter import OpenRouterConfig
from ai36_pdf.pipeline import run_pipeline


ROOT = Path(__file__).resolve().parents[1]
BATCH = ROOT / 'artifacts/deliveries/batch5_20261103.v1'


def test_reconstructed_native_rows_reach_semantic_client_and_safe_export(tmp_path):
    old = BATCH / 'runs_tesseract.v1/7161756'
    if not (old / 'prepared_document.json').is_file():
        pytest.skip('Optional real batch5 extraction fixture unavailable')

    class FakeClient:
        seen_rows = []
        mapping_calls = 0
        calls = 0

        def complete_json(self, messages):
            self.calls += 1
            data = json.loads(messages[1]['content'])
            if 'context' not in data:
                return {'suggestions': [], 'unresolved_questions': []}
            if 'field_catalog' in data['context']:
                self.mapping_calls += 1
                assert data['context']['sheet'] == 'ВЛ-0,4кВ'
                return {'items': [], 'questions': []}
            self.seen_rows.extend(data['context']['logical_rows'])
            if 'p48:native_text:7' in data['allowed_evidence_ids']:
                return {'items': [{'mark_raw': 'NC 20.1',
                    'description_raw': 'Скрепа для ленты 22х20х14 мм 100 штук',
                    'unit_raw': 'упак', 'quantity_raw': '0,08', 'parent_entity_id': None,
                    'scope': 'type_reference', 'category': 'other',
                    'evidence_refs': ['p48:native_text:7']}], 'questions': []}
            return {'items': [], 'questions': []}

    from ai36_pdf.template import derive_blank_template
    parent = json.loads((ROOT / 'artifacts/templates/canonical_template_profile.v7.json').read_text())
    blank = tmp_path / 'notes-blank.xlsx'
    profile = derive_blank_template(ROOT / 'artifacts/templates/canonical_blank.v7.xlsx', blank,
        template_id='semantic-test-notes', parent_profile=parent,
        body_start_rows={name: sheet['body_start_row'] for name, sheet in parent['sheets'].items()},
        notes_sheets=['ВЛ-0,4кВ'], notes_layout='source_rows', notes_capacity=2048)
    profile_path = tmp_path / 'notes-profile.json'
    profile_path.write_text(json.dumps(profile, ensure_ascii=False))
    client = FakeClient()
    output = tmp_path / 'run'
    args = build_parser().parse_args(['run', '--extracted', str(old / 'prepared_document.json'),
        '--metadata', str(BATCH / 'incoming/7161756/project_metadata.json'),
        '--discovery', str(old / 'object_discovery.json'),
        '--profile', str(profile_path),
        '--template', str(blank),
        '--sheet', 'ВЛ-0,4кВ', '--output', str(output), '--allow-external-llm',
        '--pdf-only', '--require-notes', '--no-numeric-check', '--env-file', str(tmp_path / 'absent.env')])
    config = OpenRouterConfig('fake-key', 'fake-model', 'https://openrouter.ai/api/v1', 30)
    with patch('ai36_pdf.openrouter.OpenRouterConfig.from_env', return_value=config), contextlib.redirect_stdout(io.StringIO()):
        report = run_pipeline(args, client=client)
    assert client.calls > 0
    assert client.mapping_calls and report['semantic_mapping_status'] == 'completed'
    assert any(r.get('mark_raw') == 'NC 20.1' for r in client.seen_rows)
    assert any(r['item_kind'] == 'work_row' and r['page'] == 49 for r in client.seen_rows)
    semantics = json.loads((output / 'engineering_semantics.json').read_text())
    assert semantics['items'][0]['mark_raw'] == 'NC 20.1'
    assert report['engineering_items'] == 1
    assert report['template_integrity'] == 'passed'
    review = json.loads((output / 'filled.review.json').read_text())
    assert Path(review['explicit_semantic_mapping']['path']) == output/'semantic_mapping.json'
    assert review['material_relations'] == []
    trace = json.loads((output / 'filled.mapping_trace.json').read_text())['entries']
    assert not any(e['field_key'].startswith('material.') or e['field_key'] == 'support.other_materials' for e in trace)
    assert any(e['cell'].startswith('AW') for e in trace)
