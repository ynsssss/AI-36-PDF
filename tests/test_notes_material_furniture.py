"""Furniture-only allocation notes are archived, never re-emitted as Notes."""
import json
from pathlib import Path

import pytest

from ai36_pdf.cli import main
from ai36_pdf.notes import collect_notes, partition_material_note_furniture
from ai36_pdf.template import derive_blank_template

ROOT = Path(__file__).resolve().parents[1]
BATCH = ROOT / 'artifacts/deliveries'
ALLOC = {
    'aggregate_specification_without_support_matrix',
    'support_type_without_individual_parent',
    'support_category_without_individual_parent',
    'allocation_not_established',
}


def _note(raw, reason='aggregate_specification_without_support_matrix', **fields):
    note = {
        'note_id': 'n-' + str(abs(hash(raw))),
        'source_id': 'src-1',
        'source_ids': ['src-1'],
        'document_sha256': 'd' * 64,
        'source_position': {'page': 43, 'block_indices': [0]},
        'reason': reason,
        'evidence_refs': [{'document_sha256': 'd' * 64, 'page': 43, 'block_indices': [0]}],
        'parent_entity_id': None,
        'representation_kind': 'uncertainty',
        'raw_text': raw,
        'text': 'Источник PDF: ' + raw,
    }
    note.update(fields)
    return note


@pytest.mark.parametrize('raw,code', [
    ('|Дата', 'title_block_label'),
    ('-', 'punctuation_only'),
    ('Иесниченко ИН.', 'signature_only'),
])
def test_exact_furniture_fragments_are_withheld_with_full_evidence(raw, code):
    original = _note(raw)
    kept, diagnostics = partition_material_note_furniture([original])

    assert kept == []
    assert len(diagnostics) == 1
    assert diagnostics[0]['diagnostic_code'] == code
    assert diagnostics[0]['raw_text'] == raw
    assert diagnostics[0]['evidence_refs'] == original['evidence_refs']
    assert diagnostics[0]['source_ids'] == original['source_ids']


def test_substantive_unknown_materials_and_numeric_text_stay_in_notes():
    raws = [
        'Труба гофрированная ПНД D=25 мм с зондом легкая; м; 1,5',
        '13',
        '5',
        '1 лист',
        'Исходный текст недоступен; см. ссылки на свидетельства.',
    ]
    kept, diagnostics = partition_material_note_furniture([_note(raw) for raw in raws])

    assert [note['raw_text'] for note in kept] == raws
    assert diagnostics == []


def test_other_reason_codes_are_never_filtered():
    note = _note('|Дата', reason='unsupported_table_headers')
    kept, diagnostics = partition_material_note_furniture([note])

    assert kept == [note]
    assert diagnostics == []


def test_multi_source_and_consolidated_notes_stay_in_notes():
    multi = _note('|Дата', source_ids=['a', 'b'])
    refs = _note('-', evidence_refs=[
        {'document_sha256': 'd' * 64, 'page': 1, 'block_indices': [0]},
        {'document_sha256': 'd' * 64, 'page': 2, 'block_indices': [1]},
    ])
    consolidated = _note('|Дата\nлист')

    kept, diagnostics = partition_material_note_furniture([multi, refs, consolidated])

    assert kept == [multi, refs, consolidated]
    assert diagnostics == []


@pytest.mark.parametrize('pd_id,page,raw', [
    ('7161756', 43, '|Дата'),
    ('7162127', 19, '-'),
])
def test_saved_review_notes_withhold_expected_furniture_and_retain_archive(pd_id, page, raw):
    rework = BATCH / 'batch5_rework_20261109.v1' / pd_id
    prepared = BATCH / 'batch5_20261103.v1/runs_tesseract.v1' / pd_id / 'prepared_document.json'
    if not prepared.is_file():
        pytest.skip(f'Optional saved source unavailable: {prepared}')
    extracted = json.loads(prepared.read_text())
    facts = json.loads((rework / 'filled.facts.json').read_text())
    review = json.loads((rework / 'filled.review.json').read_text())

    notes = collect_notes(extracted, facts, review, {})
    target = [note for note in notes
              if note['source_position'].get('page') == page
              and note['raw_text'] == raw and note['reason'] in ALLOC]
    assert target, 'saved source must still contain the original noisy note'

    kept, diagnostics = partition_material_note_furniture(notes)
    kept_ids = {note['note_id'] for note in kept}
    archived = {item['note_id']: item for item in diagnostics}

    for note in target:
        assert note['note_id'] not in kept_ids
        assert archived[note['note_id']]['raw_text'] == raw
        assert archived[note['note_id']]['evidence_refs'] == note['evidence_refs']
        assert archived[note['note_id']]['diagnostic_code']
    # Substantive unknown quantities on the same review remain untouched.
    assert any('Труба гофрированная' in note['raw_text'] for note in kept)
    assert all(note.get('diagnostic_code') is None for note in kept)


def _notes_profile(tmp_path):
    parent = json.loads((ROOT / 'artifacts/templates/canonical_template_profile.v7.json').read_text())
    blank = tmp_path / 'notes-blank.xlsx'
    profile = derive_blank_template(
        ROOT / 'artifacts/templates/canonical_blank.v7.xlsx', blank,
        template_id='notes-furniture-test', notes_sheets=['ВЛ-0,4кВ'],
        parent_profile=parent,
        body_start_rows={name: sheet['body_start_row'] for name, sheet in parent['sheets'].items()})
    path = tmp_path / 'notes-profile.json'
    path.write_text(json.dumps(profile, ensure_ascii=False))
    return blank, path


def test_public_complete_archives_furniture_and_keeps_coverage(tmp_path):
    source = BATCH / 'batch5_20261103.v1/runs_tesseract.v1/7161756'
    if not (source / 'prepared_document.json').is_file():
        pytest.skip('Optional batch5 source unavailable')
    blank, profile = _notes_profile(tmp_path)
    output = tmp_path / 'filled.xlsx'
    assert main([
        'complete', str(source / 'prepared_document.json'),
        '--metadata', str(BATCH / 'batch5_20261103.v1/incoming/7161756/project_metadata.json'),
        '--discovery', str(source / 'object_discovery.json'),
        '--engineering-semantics', str(source / 'engineering_semantics.json'),
        '--template', str(blank), '--profile', str(profile), '--sheet', 'ВЛ-0,4кВ',
        '--pdf-only', '--require-notes', '--no-review-workbook', '--output', str(output),
    ]) == 0
    review = json.loads(output.with_suffix('.review.json').read_text())

    assert not any(note['raw_text'] == '|Дата' and note['reason'] in ALLOC
                   for note in review['notes'])
    archive = [item for item in review['parser_diagnostics_archive']
               if item.get('diagnostic_code')]
    assert any(item['raw_text'] == '|Дата'
               and item['source_position'].get('page') == 43 for item in archive)
    assert any('Труба гофрированная' in note['raw_text'] for note in review['notes'])
    # Coverage reflects only the kept Notes; archived diagnostics are not re-emitted.
    assert {note['note_id'] for note in review['notes']} == {
        note['note_id'] for note in review['notes_coverage']}
