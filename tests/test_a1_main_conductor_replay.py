"""Offline 7161756 regression using the original, hash-bound replay inputs."""
import json
import os
from pathlib import Path
import socket

import pytest
from openpyxl import load_workbook
from openpyxl.utils.cell import coordinate_to_tuple

from ai36_pdf.cli import main


ROOT = Path(os.environ.get('AI36_A1_REPLAY_ROOT', Path(__file__).resolve().parents[1]))
ARTIFACTS = ROOT / 'artifacts'
RUN = ARTIFACTS / 'deliveries/batch5_20261103.v1/runs_tesseract.v1/7161756'
REVIEW = ARTIFACTS / 'deliveries/batch5_rework_20261112.evidence.v1'
SEMANTIC = ARTIFACTS / 'research/7161756.semantic-mapping.v1/semantic_mapping.json'
MAIN = 'СИП-2 3x25+1x54,6'
DESCENT = 'СИП-4 4x16'


@pytest.mark.parametrize('channel,page', [
    ('semantic', 48), ('discovery', 48),
    ('semantic', 37), ('discovery', 37),
    ('semantic', 39), ('discovery', 39),
    ('semantic', 'unbound'), ('discovery', 'unbound'),
    ('ordinary', None),
])
def test_real_conductor_mark_replay(tmp_path, monkeypatch, channel, page):
    if not SEMANTIC.is_file() or not (RUN / 'prepared_document.json').is_file():
        pytest.skip('local 7161756 replay inputs not installed')

    def deny_network(*args, **kwargs):
        pytest.fail('offline replay attempted a network connection')

    monkeypatch.setattr(socket.socket, 'connect', deny_network)
    monkeypatch.setattr(socket.socket, 'connect_ex', deny_network)
    monkeypatch.setenv('PYTHON_DOTENV_DISABLED', '1')
    discovery_path = REVIEW / 'object_discovery.reviewed.json'
    semantic_path = SEMANTIC
    ref = {37: 'p37:ocr:19', 39: 'p39:ocr:13', 48: 'p48:native_text:6',
           'unbound': 'p39:ocr:30'}.get(page)
    if page is not None:
        discovery = json.loads(discovery_path.read_text())
        semantic = json.loads(semantic_path.read_text())
        for artifact in (discovery, semantic):
            artifact['items'] = [i for i in artifact['items'] if i['field_key'] != 'conductor.mark']

        mark = DESCENT if page == 48 else MAIN
        item = dict(entity_type='line', entity_label=None, field_key='conductor.mark',
                    raw_value=mark, unit=None, evidence_refs=[ref])
        if channel == 'discovery':
            discovery['items'].append(dict(item, existing='unknown'))
        else:
            semantic['items'].append(dict(item, source_page=39 if page == 'unbound' else page, normalized_value=mark,
                                          normalization='verbatim', rationale='Цитата PDF'))
        discovery_path, semantic_path = (tmp_path / (name + '.json') for name in ('discovery', 'semantic'))
        discovery_path.write_text(json.dumps(discovery, ensure_ascii=False))
        semantic_path.write_text(json.dumps(semantic, ensure_ascii=False))

    output = tmp_path / 'filled.xlsx'
    sheet = 'ВЛ-0,4кВ'
    assert main(['complete', str(RUN / 'prepared_document.json'), '--output', str(output),
                 '--no-review-workbook', '--pdf-only', '--profile',
                 str(ARTIFACTS / 'templates/canonical_template_profile.v10.json'), '--template',
                 str(ARTIFACTS / 'templates/canonical_blank.v10.xlsx'), '--sheet', sheet,
                 '--metadata', str(RUN.parents[1] / 'incoming/7161756/project_metadata.json'),
                 '--discovery', str(discovery_path), '--semantic-mapping', str(semantic_path),
                 '--standard-applications', str(REVIEW / 'standard_applications.json'),
                 '--engineering-semantics', str(RUN / 'engineering_semantics.json'),
                 '--llm-suggestions', str(RUN / 'llm_suggestions.json')]) == 0
    trace = json.loads(output.with_suffix('.mapping_trace.json').read_text())['entries']
    marks = [e for e in trace if e.get('sheet') == sheet and e.get('cell')]
    descent = [e for e in marks if e['field_key'] == 'equipment.mark'
               and e['entity_id'] == 'equipment:f2a0736042e0:local:2']
    assert len(descent) == 1
    assert descent[0]['row_role'] == 'equipment' and descent[0]['value'] == DESCENT
    assert 'p48:native_text:6' in {p['config'].get('evidence_id') for p in descent[0]['provenance']}
    main_marks = [e for e in marks if e['field_key'] == 'conductor.mark']
    wb = load_workbook(output)
    try:
        cell = wb[sheet].cell(*coordinate_to_tuple(descent[0]['cell']))
        assert (cell.value, cell.data_type) == (DESCENT, 's')
        if page in (48, 'unbound') or channel == 'discovery':
            # A singleton OCR proposal passes the role gate but still lacks
            # the independent confirmation required by Discovery's resolver.
            assert not main_marks
        else:
            assert len(main_marks) == 1
            entry = main_marks[0]
            assert (entry['entity_id'], entry['row_role'], entry['value']) == ('line:1', 'conductor', MAIN)
            cell = wb[sheet].cell(*coordinate_to_tuple(entry['cell']))
            assert (cell.value, cell.data_type) == (MAIN, 's')
    finally:
        wb.close()
    review = json.loads(output.with_suffix('.review.json').read_text())
    if page in (48, 'unbound'):
        excluded = (review['semantic_mapping']['rejected_items'] if channel == 'semantic'
                    else review['conductor_scope_review']['excluded'])
        reason = ('all_cited_evidence_is_type_material_table_row' if page == 48
                  else 'main_conductor_role_unproven')
        entry = next(e for e in excluded if e['item']['evidence_refs'] == [ref] and e['reason'] == reason)
        if page == 48:
            assert entry['evidence'][0]['text'].split()[-2] == '7'
    elif page in (37, 39):
        admitted = (review['semantic_mapping']['conductor_mark_role_proofs'] if channel == 'semantic'
                    else review['conductor_scope_review']['admitted'])
        entry = next(e for e in admitted if e['item']['evidence_refs'] == [ref])
        assert entry['role_proof']['role'] == ('line_installation_work_row' if page == 37
                                              else 'line_construction_clause')
