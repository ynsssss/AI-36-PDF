"""Offline regression for support identity when OCR splits a circuit across lines."""
import json
import os
from pathlib import Path
import socket

from openpyxl import load_workbook
import pytest

from ai36_pdf.cli import main
from ai36_pdf.support_identity import wrapped_ktp_support_refs


ROOT = Path(__file__).resolve().parents[1]
SHEET = 'ВЛ-0,4кВ'
ENTITY = 'support:f2cbb8c3cbf3:local:23'


def load(path):
    return json.loads(path.read_bytes())


@pytest.mark.parametrize('case', ['agree', 'missing', 'rival_supply', 'next_page', 'distant',
                                 'two_next_lines', 'same_prefix_unproved'])
def test_wrapped_ktp_needs_a_unique_full_continuation_for_each_ref(case):
    def ocr(page, index, text, box) -> dict:
        return dict(page=page, source='ocr', block_index=index, evidence_id=f'p{page}:ocr:{index}',
                    text=text, bbox_px=box)

    head = ocr(1, 0, 'от опоры №47 ВЛ 0,4 кВ Л.5 КТП-', [20, 10, 220, 35])
    tail = ocr(1, 1, '312, ориентировочной протяженностью', [10, 30, 260, 55])
    records = [head, tail]
    if case == 'missing':
        records.pop()
    elif case == 'rival_supply':
        tail['text'] = tail['text'].replace('312', '3120')
    elif case == 'next_page':
        tail.update(page=2, evidence_id='p2:ocr:1')
    elif case == 'distant':
        tail['bbox_px'] = [10, 130, 260, 155]
    elif case == 'two_next_lines':
        records.append(ocr(1, 2, '313, ориентировочной протяженностью', [10, 32, 260, 57]))
    elif case == 'same_prefix_unproved':
        # Although p1 has proof, p2 yields the same partial replay key.
        records.append(ocr(2, 0, 'от опоры №47 ВЛ 0,4 кВ Л.5', [20, 10, 220, 35]))
    assert wrapped_ktp_support_refs({r['evidence_id']: r for r in records}, '47',
                                    ('0.4', 'вл', 'л', '5', 'ктп', '312')) == (
                                        {'p1:ocr:0': 'p1:ocr:1'} if case == 'agree' else {})


def test_7161382_wrap_keeps_one_support_and_its_citations(tmp_path, monkeypatch):
    source = os.environ.get('AI36_S23_INPUT_ROOT')
    if not source:
        pytest.skip('Set AI36_S23_INPUT_ROOT to the original checkout for the 7161382 replay')
    source = Path(source)
    incoming = source / 'artifacts/deliveries/batch5_20261103.v1/incoming/7161382'
    saved = source / 'artifacts/evaluation/blind5.v1/runs/7161382'
    templates = ROOT / 'artifacts/templates'
    out = tmp_path / 'replay'

    def forbidden(*args, **kwargs):
        pytest.fail('Offline replay attempted networking')

    monkeypatch.setattr(socket.socket, 'connect', forbidden)
    assert main(['run', '--pdf', str(incoming / 'source.pdf'), '--ocr-cache',
                 str(saved.parent.parent / 'ocr/7161382/extracted_document.json'),
                 '--replay-llm', '--no-numeric-check', '--no-review-workbook', '--pdf-only',
                 '--output', str(out), '--sheet', SHEET,
                 '--template', str(templates / 'canonical_blank.v10.xlsx'),
                 '--profile', str(templates / 'canonical_template_profile.v10.json'),
                 '--metadata', str(incoming / 'project_metadata.json'),
                 '--discovery', str(saved / 'object_discovery.json'),
                 '--engineering-semantics', str(saved / 'engineering_semantics.json'),
                 '--llm-suggestions', str(saved / 'llm_suggestions.json'),
                 '--semantic-mapping', str(source / 'artifacts/evaluation/semantic-portability-verified.v1/'
                                          '7161382.semantic-prefix.rebuilt.json')]) == 0
    facts = load(out / 'filled.facts.json')
    assert [entity['entity_id'] for entity in facts['entities']
            if entity['entity_type'] == 'support' and entity['entity_id'].endswith(':23')] == [ENTITY]
    support_facts = [fact for fact in facts['facts'] if fact['entity_id'] == ENTITY]
    assert {fact['field_key'] for fact in support_facts if fact['status'] == 'present'} == {
        'support.drawing_label', 'support.existing_kind', 'support.object_kind'}
    label = next(fact for fact in support_facts if fact['field_key'] == 'support.drawing_label')
    assert {loc['config']['evidence_id'] for cand in label['candidates']
            for loc in cand['provenance']} == {'p2:ocr:3', 'p4:native_text:8'}
    review = load(out / 'filled.review.json')
    evidence = review['support_wrapped_circuit_proofs'][ENTITY]
    assert evidence == {'p2:ocr:3': 'p2:ocr:4', 'p9:ocr:8': 'p9:ocr:9'}
    assert review['support_parent_proofs'][ENTITY] == {
        'line_id': 'line:1', 'circuit': ['0.4', 'вл', 'л', '2', 'ктп', '468'],
        'evidence_refs': ['p4:native_text:8']}
    trace = load(out / 'filled.mapping_trace.json')['entries']
    cells = [e['cell'] for e in trace if e['field_key'] == 'support.drawing_label' and e['value'] == '№23']
    assert cells == ['O5']
    wb = load_workbook(out / 'filled.xlsx')
    assert (wb[SHEET]['O5'].value, wb[SHEET]['O5'].data_type) == ('№23', 's')
    wb.close()
