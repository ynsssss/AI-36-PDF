"""Read back document-level unresolved binding notes from the public CLI."""
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from openpyxl import load_workbook

pytest.importorskip('scripts.export_research_notes')

REPO = Path(__file__).resolve().parents[1]
BLANK = REPO / 'artifacts/templates/canonical_blank.v10.xlsx'
PROFILE = REPO / 'artifacts/templates/canonical_template_profile.v10.json'
SHEET = 'ВЛ-0,4кВ'
NOTES_COLUMN = 'AW'
SUBJECT_NAME = 'ЩУ испытательный (синтетика)'
SUBJECT_ID = 'vshchu1'

pytestmark = pytest.mark.skipif(
    not (BLANK.is_file() and PROFILE.is_file()),
    reason='registered v10 blank template and profile are unavailable')


def _write_synthetic_pdf(directory):
    import pymupdf
    path = directory / 'synthetic_target.pdf'
    document = pymupdf.open()
    for number in range(1, 4):
        page = document.new_page()
        page.insert_text((72, 72), f'Synthetic test page {number}: goal-gap export probe')
    document.save(str(path))
    document.close()
    return path, hashlib.sha256(path.read_bytes()).hexdigest()


def _registry():
    return {'objects': [
                {'id': 'line1', 'type': 'Линия', 'name': 'Синтетическая ВЛ 0,4 кВ (тест)'},
                {'id': SUBJECT_ID, 'type': 'ВЩУ', 'name': SUBJECT_NAME},
                {'id': 'pole1', 'type': 'Опора', 'name': 'Синтетическая опора СВ 95 №7 (тест)'}],
            'facts': [], 'relations': []}


def _write_run(directory, pdf, sha, *, registry, result_extra=(), observations=()):
    run = directory / 'research_run'
    (run / 'observations').mkdir(parents=True)
    (run / 'input_manifest.json').write_text(json.dumps(
        {'inputs': {'target': {'path': str(pdf), 'sha256': sha}}}, ensure_ascii=False))
    result = {'stop_reason': 'limit_calls',
              'active_goal_status': 'open',
              'goal_gap': {'reason': 'individual_parent_missing_or_ambiguous',
                          'subject_id': SUBJECT_ID, 'candidate_relation_ids': [],
                          'evidence_ids': []},
              'questions': [], 'admission_status': 'proposals_only_not_export_authority',
              'rejected_proposals': [], 'registry': registry}
    result.update(result_extra)
    (run / 'run').mkdir()
    (run / 'run/result.json').write_text(json.dumps(result, ensure_ascii=False, indent=2))
    for observation in observations:
        serial = observation['observation_id'].split(':')[1]
        (run / 'observations' / f'observation_{serial.zfill(3)}.json').write_text(
            json.dumps(observation, ensure_ascii=False))
    return run


def _target_observation(sha):
    return {'observation_id': 'observation:1', 'tool': 'text',
            'source': {'document': 'target', 'document_sha256': sha, 'page': 3}}


def _export(run, output):
    return subprocess.run(
        [sys.executable, "-m", "scripts.export_research_notes", '--run', str(run), '--blank', str(BLANK),
         '--profile', str(PROFILE), '--sheet', SHEET, '--output', str(output)],
        cwd=str(REPO), capture_output=True, text=True,
        env={**os.environ, 'PYTHONPATH': str(REPO)})


def _changed_cells(output):
    blank = load_workbook(BLANK, data_only=False)
    filled = load_workbook(output, data_only=False)
    left, right = blank[SHEET], filled[SHEET]
    changed = []
    for row in range(1, max(left.max_row, right.max_row) + 1):
        for column in range(1, max(left.max_column, right.max_column) + 1):
            before, after = left.cell(row, column).value, right.cell(row, column).value
            if before != after:
                changed.append((right.cell(row, column).coordinate, before, after))
    return filled, changed


def _assert_only_notes_changed(filled, changed):
    for coordinate, _, _ in changed:
        assert coordinate.startswith(NOTES_COLUMN), f'unexpected non-Notes change: {coordinate}'
        assert int(coordinate[len(NOTES_COLUMN):]) >= 10, \
            f'engineering/header row was substituted: {coordinate}'
    for name in filled.sheetnames:
        for row in filled[name].iter_rows():
            for cell in row:
                if cell.value is not None and SUBJECT_NAME in str(cell.value):
                    assert name == SHEET and cell.column_letter == NOTES_COLUMN, \
                        f'engineering substitution of the subject string: {name}!{cell.coordinate}'


def test_open_goal_without_alternatives_reaches_notes(tmp_path):
    pdf, sha = _write_synthetic_pdf(tmp_path)
    run = _write_run(tmp_path, pdf, sha, registry=_registry())
    completed = _export(run, tmp_path / 'out.xlsx')
    assert completed.returncode == 0, completed.stderr
    trace = json.loads(completed.stdout)
    assert len(trace) == 1
    assert 'research:goal_gap:vshchu1' in trace[0]['note_ids']
    assert trace[0]['cell'] == f'{NOTES_COLUMN}10'
    assert trace[0]['provenance'] == []
    filled, changed = _changed_cells(tmp_path / 'out.xlsx')
    assert [coordinate for coordinate, _, _ in changed] == [f'{NOTES_COLUMN}10']
    _assert_only_notes_changed(filled, changed)
    text = filled[SHEET][f'{NOTES_COLUMN}10'].value
    assert SUBJECT_NAME in text
    assert 'опора не присвоена' in text
    assert 'Подтверждающего наблюдения нет' in text
    assert 'Страницы PDF' not in text
    assert 'предварительный' in text and 'limit_calls' in text
    assert 'В инженерные поля не внесено.' in text


def test_existing_alternatives_note_is_preserved_and_goal_gap_added(tmp_path):
    pdf, sha = _write_synthetic_pdf(tmp_path)
    registry = _registry()
    registry['relations'] = [{
        'id': 'r_mount', 'object': SUBJECT_ID, 'field': 'монтаж (выноска)',
        'value': None, 'unit': None, 'raw': 'Монтаж ЩУ испытательного (выноска)',
        'evidence_ids': ['observation:1'], 'basis': 'inter-page',
        'alternatives': ['на отдельно стоящей опоре', 'на стене здания'],
        'parent': 'pole1', 'observable_basis': 'синтетическая проверка: линия выноски не читается'}]
    run = _write_run(tmp_path, pdf, sha, registry=registry,
                     observations=[_target_observation(sha)])
    completed = _export(run, tmp_path / 'out.xlsx')
    assert completed.returncode == 0, completed.stderr
    trace = json.loads(completed.stdout)
    assert {tuple(entry['note_ids']) for entry in trace} == {
        ('research:goal_gap:vshchu1',), ('research:relations:r_mount',)}
    filled, changed = _changed_cells(tmp_path / 'out.xlsx')
    assert sorted(coordinate for coordinate, _, _ in changed) == \
        [f'{NOTES_COLUMN}10', f'{NOTES_COLUMN}11']
    _assert_only_notes_changed(filled, changed)
    texts = {filled[SHEET][coordinate].value for coordinate, _, _ in changed}
    assert ('Требует проверки: ЩУ испытательный (синтетика) — монтаж (выноска).\n'
            'Страницы PDF: 3.\n'
            'Чтение агента: Монтаж ЩУ испытательного (выноска)\n'
            'Варианты агента: на отдельно стоящей опоре; на стене здания.\n'
            'В инженерные поля не внесено.') in texts
    gap_note = next(text for text in texts if 'опора не присвоена' in text)
    assert 'Подтверждающего наблюдения нет' in gap_note


def test_goal_gap_with_missing_observation_is_rejected(tmp_path):
    pdf, sha = _write_synthetic_pdf(tmp_path)
    run = _write_run(tmp_path, pdf, sha, registry=_registry(),
                     result_extra={'goal_gap': {
                         'reason': 'individual_parent_missing_or_ambiguous',
                         'subject_id': SUBJECT_ID, 'candidate_relation_ids': [],
                         'evidence_ids': ['observation:9']}})
    completed = _export(run, tmp_path / 'out.xlsx')
    assert completed.returncode != 0
    assert 'Unverified target observation: observation:9' in completed.stderr


def test_goal_gap_rejects_page_beyond_target_pdf(tmp_path):
    pdf, sha = _write_synthetic_pdf(tmp_path)
    observation = _target_observation(sha)
    observation['source']['page'] = 4  # The fixture has three pages.
    run = _write_run(tmp_path, pdf, sha, registry=_registry(),
                     result_extra={'goal_gap': {'subject_id': SUBJECT_ID,
                                               'evidence_ids': ['observation:1']}},
                     observations=[observation])
    output = tmp_path / 'out.xlsx'
    completed = _export(run, output)
    assert completed.returncode != 0
    assert 'No source page for observation: observation:1' in completed.stderr
    assert not output.exists()


def test_goal_gap_with_valid_observation_lists_pages_without_preliminary_mark(tmp_path):
    pdf, sha = _write_synthetic_pdf(tmp_path)
    run = _write_run(tmp_path, pdf, sha, registry=_registry(),
                     result_extra={'stop_reason': 'requires_source_or_decision',
                                   'goal_gap': {
                                       'reason': 'individual_parent_missing_or_ambiguous',
                                       'subject_id': SUBJECT_ID,
                                       'candidate_relation_ids': [],
                                       'evidence_ids': ['observation:1']}},
                     observations=[_target_observation(sha)])
    completed = _export(run, tmp_path / 'out.xlsx')
    assert completed.returncode == 0, completed.stderr
    trace = json.loads(completed.stdout)
    assert trace[0]['provenance'] == [{'observation_id': 'observation:1', 'page': 3}]
    filled, changed = _changed_cells(tmp_path / 'out.xlsx')
    assert [coordinate for coordinate, _, _ in changed] == [f'{NOTES_COLUMN}10']
    _assert_only_notes_changed(filled, changed)
    text = filled[SHEET][f'{NOTES_COLUMN}10'].value
    assert 'Страницы PDF: 3.' in text
    assert 'опора не присвоена' in text
    assert 'предварительн' not in text
