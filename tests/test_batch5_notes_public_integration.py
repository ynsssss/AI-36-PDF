"""Public offline replay of real saved inputs; never a new model extraction."""
import hashlib
import json
import socket
from pathlib import Path

import pytest
from ai36_pdf.cli import main

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'artifacts/deliveries/batch5_20261103.v1'
EVIDENCE = ROOT / 'artifacts/deliveries/batch5_rework_20261112.evidence.v1'


@pytest.mark.parametrize('project', ['7161756', '7162127'])
def test_public_completion_preserves_every_note_source_and_only_marks_confirmed_relations(tmp_path, monkeypatch, project):
    run = BASE / 'runs_tesseract.v1' / project
    inputs = [run / 'prepared_document.json', run / 'llm_suggestions.json', run / 'engineering_semantics.json',
              BASE / 'incoming' / project / 'project_metadata.json']
    discovery = EVIDENCE / 'object_discovery.reviewed.json' if project == '7161756' else run / 'object_discovery.json'
    inputs.append(discovery)
    if project == '7161756':
        inputs.append(EVIDENCE / 'standard_applications.json')
    if not all(path.is_file() for path in inputs):
        pytest.skip('Real saved source and reviewed evidence artifacts are unavailable')
    before = {path: hashlib.sha256(path.read_bytes()).hexdigest() for path in inputs}

    def deny_network(*args, **kwargs):
        raise AssertionError('An offline replay must not make paid/provider calls')
    monkeypatch.setattr(socket.socket, 'connect', deny_network)
    output = tmp_path / 'filled.xlsx'
    args = ['complete', str(inputs[0]), '--llm-suggestions', str(inputs[1]),
            '--engineering-semantics', str(inputs[2]), '--metadata', str(inputs[3]),
            '--discovery', str(discovery), '--profile', str(ROOT / 'artifacts/templates/canonical_template_profile.v10.json'),
            '--template', str(ROOT / 'artifacts/templates/canonical_blank.v10.xlsx'),
            '--sheet', 'ВЛ-0,4кВ', '--output', str(output), '--pdf-only', '--require-notes', '--no-review-workbook']
    if project == '7161756':
        args.extend(['--standard-applications', str(inputs[-1])])
    assert main(args) == 0
    review = json.loads(output.with_suffix('.review.json').read_text())
    ledger = {note['note_id']: note for note in review['notes_source_ledger']}
    represented = {identity for note in review['notes']
                   for identity in note.get('compacted_note_ids', [note['note_id']])}
    archived = {note['note_id'] for note in review.get('parser_diagnostics_archive', []) if 'note_id' in note}
    assert set(ledger) <= represented | archived
    compacted = [note for note in review['notes'] if note.get('compacted_note_ids')]
    assert compacted
    for combined in compacted:
        originals = [ledger[identity] for identity in combined['compacted_note_ids']]
        assert all(note['raw_text'] in combined['raw_text'] for note in originals)
        assert set(combined['source_ids']) == {alias for note in originals for alias in note['source_ids']}
        encode = lambda ref: json.dumps(ref, sort_keys=True)
        assert set(map(encode, combined['evidence_refs'])) == {encode(ref) for note in originals for ref in note['evidence_refs']}
    assert all(note['raw_text'] and not note['raw_text'].startswith('Поле: ')
               for note in review['notes'] if note['source_position'].get('page') is None)
    if project == '7161756':
        assert len(review['material_relations']) == 7
        assert all(relation.get('status') == 'resolved' for relation in review['material_relations'])
        assert not any(note['reason'] == 'material_relations' for note in review['notes'])
    assert before == {path: hashlib.sha256(path.read_bytes()).hexdigest() for path in inputs}
