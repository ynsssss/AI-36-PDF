"""Exercise parent validation both before and during public Excel completion."""
import json
from pathlib import Path

import pytest
from openpyxl import load_workbook

from ai36_pdf.cli import build_parser, main
from ai36_pdf.discovery import records_for_discovery
from ai36_pdf.llm_batch import _digest
from ai36_pdf.openrouter import OpenRouterConfig
from ai36_pdf.pipeline import run_pipeline
from test_semantic_mapping_vl610 import semantic_artifact, SHEET

ROOT = Path(__file__).resolve().parents[1]
SAVED = ROOT / 'artifacts/chulpanovo/vl610.v1'
TEMPLATES = ROOT / 'artifacts/templates'


def _read(path):
    return json.loads(path.read_text())


def _write(path, payload):
    path.write_text(json.dumps(payload, ensure_ascii=False))
    return str(path)


def test_run_and_complete_resolve_same_canonical_parents(tmp_path, monkeypatch):
    if not (SAVED / 'extracted_document.json').is_file():
        pytest.skip('Saved Chulpanovo extraction is not installed')
    doc = _read(SAVED / 'extracted_document.json')
    if not Path(doc['document']['path']).is_file():
        pytest.skip('Original PDF required for public run is not installed')
    discovery = _read(SAVED / 'discovery.json')
    native = next(p for p in doc['pages'] if p['native_text']['status'] == 'usable')
    blocks = native['native_text']['blocks']
    circuit = 'ВЛ-10кВ ф.01 ПС Чулпаново'
    digest = doc['document']['sha256']

    def add(text):
        ref = f'p{native["page"]}:native_text:{len(blocks)}'
        blocks.append({'text': text, 'bbox_pt': [10, 10, 400, 30]})
        return ref

    def entity(number):
        return f'support:{digest[:12]}:local:{number}'

    for number in range(199, 205):
        ref = add(f'Опора №{number} ' + (circuit if number != 204 else 'существующая'))
        discovery['items'].append({'entity_type': 'support', 'entity_label': f'№{number}',
            'existing': 'existing', 'field_key': 'support.drawing_label', 'raw_value': f'№{number}',
            'unit': None, 'evidence_refs': [ref]})

    cases = [
        ('support:200', 200, circuit, entity(200)),
        ('support:203', 203, circuit, entity(203)),
        (entity(203), 203, circuit, entity(203)),
        ('support:203', 203, 'ВЛ-10кВ ф.01 ПС Другая', None),
        ('support:203', 203, 'ВЛ-10кВ ф.01 ПС Чулпаново северная', None),
        ('support:203', 203, 'ВЛ-10кВ ф.03 ПС Чулпаново', None),
        ('support:203', 203, 'ВЛЗ-10кВ ф.01 ПС Чулпаново', None),
        ('support:203', 203, 'ВЛ-10кВ ф.01', None),
        (entity(203), 203, 'ВЛ-10кВ ф.01 ПС Другая', None),
        (entity(203), 203, 'ф.03 ПС Чулпаново', None),
        ('support:204', 204, '', None),
        (entity(204), 204, '', None),
        (entity(999), 999, circuit, None),
        (f'support:{digest[:12]}:semantic:invented:203', 203, circuit, None),
    ]
    items = []
    for parent, number, names, _ in cases:
        phrase = f'Изоляторы для опоры №{number}'
        items.append({'mark_raw': None, 'description_raw': phrase, 'unit_raw': None,
                      'quantity_raw': None, 'parent_entity_id': parent, 'scope': 'support',
                      'category': None, 'evidence_refs': [add(f'{phrase} {names}'.strip())]})
    discovery['covered_evidence_ids'] = [r['evidence_id'] for r in records_for_discovery(doc)]
    discovery['extracted_sha256'] = _digest(doc)
    docpath = _write(tmp_path / 'extracted.json', doc)
    discpath = _write(tmp_path / 'discovery.json', discovery)
    profile = TEMPLATES / 'canonical_template_profile.v10.json'
    template = TEMPLATES / 'canonical_blank.v10.xlsx'
    opts = ['--discovery', discpath, '--profile', str(profile), '--template', str(template),
            '--sheet', SHEET, '--no-review-workbook', '--pdf-only']

    class FakeProvider:
        def complete_json(self, messages):
            request = json.loads(messages[1]['content'])
            context = request.get('context')
            if context is None:
                return {'suggestions': [], 'unresolved_questions': []}
            if 'field_catalog' in context:
                return {'items': [], 'questions': []}
            assert 'entity_lines' not in context and 'line_marks' not in context
            return {'items': [item for item in items if item['evidence_refs'][0]
                              in request['allowed_evidence_ids']], 'questions': []}

    def network_forbidden(*args, **kwargs):
        pytest.fail('offline integration attempted a connection')

    monkeypatch.setattr('socket.socket.connect', network_forbidden)
    monkeypatch.setattr(OpenRouterConfig, 'from_env', lambda *args, **kwargs:
                        OpenRouterConfig('fake-key', 'fake-model', 'https://openrouter.ai/api/v1', 30))
    out = tmp_path / 'run'
    run_pipeline(build_parser().parse_args(['run', '--extracted', docpath, '--output', str(out),
        '--allow-external-llm', '--no-numeric-check', '--env-file', str(tmp_path / 'absent.env'),
        *opts]), client=FakeProvider())
    artifact = _read(out / 'engineering_semantics.json')
    accepted = {tuple(item['evidence_refs']) for item in artifact['items']}
    assert accepted == {tuple(item['evidence_refs']) for item, case in zip(items, cases) if case[3]}
    run_review = _read(out / 'filled.review.json')
    run_resolutions = {tuple(artifact['items'][i['item_index']]['evidence_refs']): i['canonical']
                       for i in run_review['engineering_parent_resolutions']}
    assert run_resolutions == {tuple(item['evidence_refs']): case[3]
                               for item, case in zip(items, cases) if case[3]}

    semantics = _write(tmp_path / 'all-proposals.json', {**artifact, 'items': items})
    mapping = _write(tmp_path / 'semantic.json', semantic_artifact(_read(profile), doc, []))
    complete = tmp_path / 'complete.xlsx'
    assert main(['complete', docpath, '--output', str(complete), '--engineering-semantics', semantics,
                 '--semantic-mapping', mapping, *opts]) == 0
    complete_review = _read(complete.with_suffix('.review.json'))
    assert [entry['canonical'] for entry in complete_review['engineering_parent_resolutions']] == [
        case[3] for case in cases]
    rows = {row['entity_id'] for row in complete_review['rows']}
    assert entity(200) in rows and entity(203) not in rows
    assert entity(203) in complete_review['support_parent_proofs']
    assert entity(204) not in complete_review['support_parent_proofs']
    assert any(row.get('entity_id') == entity(203) and row['reason'] == 'ROW_CAPACITY_EXCEEDED'
               for row in complete_review['unresolved_identities'])
    assert load_workbook(complete)[SHEET]['O13'].value == '№108'
