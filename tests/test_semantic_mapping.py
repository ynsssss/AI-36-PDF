import copy
import json
from pathlib import Path

import pytest

from ai36_pdf.completion import prepare_completion
from ai36_pdf.discovery import VERSION, records_for_discovery
from ai36_pdf.llm_batch import _digest
from ai36_pdf.mapping import map_structured_facts
from ai36_pdf.metadata import load_project_metadata
from ai36_pdf.semantic_mapping import (
    PROMPT_VERSION,
    apply_semantic_mapping,
    field_catalog,
    validate_semantic_result,
)
from fixture_gate import require

ROOT = Path(__file__).resolve().parents[1]


def inputs():
    root = require('artifacts/aisks/ilyin_pd7117118.v1')
    doc = json.loads((root / 'full_ocr/extracted_document.json').read_text())
    metadata = load_project_metadata(root / 'project_metadata.json',
                                     expected_document_sha256=doc['document']['sha256'])
    profile = json.loads((ROOT / 'artifacts/templates/canonical_template_profile.v7.json').read_text())
    ref = next(r['evidence_id'] for r in records_for_discovery(doc) if r['source'] == 'native_text')
    record = next(r for r in records_for_discovery(doc) if r['evidence_id'] == ref)
    raw = record['text'].split()[0]
    artifact = {
        'schema_version': '1.0.0', 'endpoint': None, 'rejected_items': [],
        'request_hashes': ['b' * 64],
        'covered_evidence_ids': [r['evidence_id'] for r in records_for_discovery(doc)],
        'source_document_sha256': doc['document']['sha256'], 'extracted_sha256': _digest(doc),
        'prompt_version': VERSION, 'provider': 'offline-test', 'model': 'offline-test',
        'items': [{'entity_type': 'line', 'entity_label': None, 'existing': 'unknown',
                   'field_key': 'line.name', 'raw_value': raw, 'unit': None,
                   'evidence_refs': [ref]}],
        'questions': [],
    }
    return doc, metadata, profile, artifact


def semantic_artifact(profile, doc, items, questions=None):
    return {
        'schema_version': '1.0.0',
        'source_document_sha256': doc['document']['sha256'],
        'extracted_sha256': _digest(doc),
        'profile_sha256': _digest(profile),
        'profile_id': profile['profile_id'],
        'sheet': 'ВЛ-0,4кВ',
        'provider': 'replay',
        'model': 'offline-semantic-test',
        'prompt_version': PROMPT_VERSION,
        'items': items,
        'questions': questions or [],
        'rejected_items': [],
    }


def test_field_catalog_contains_only_registered_targets():
    _, _, profile, _ = inputs()
    catalog = field_catalog(profile, 'ВЛ-0,4кВ')
    keys = {entry['field_key'] for entry in catalog}
    assert {'project.department', 'length.route_km', 'conductor.mark',
            'equipment.mark', 'equipment.quantity'} <= keys
    assert all(entry['column'] in profile['sheets']['ВЛ-0,4кВ']['header_paths']
               for entry in catalog)


def test_semantic_admits_source_bound_new_support_without_requiring_a_row():
    doc, metadata, profile, discovery = inputs()
    page = next(p for p in doc['pages'] if p['native_text']['status'] == 'usable')
    blocks = page['native_text']['blocks']
    items = []
    for label, quote in [('N°108/1', 'Опора №108/1'), ('оп.108/2', 'Опора №108/2'),
                         ('№108', 'Опора №108'), ('№999', 'Паспорт №999')]:
        ref = f'p{page["page"]}:native_text:{len(blocks)}'
        blocks.append({'text': quote, 'bbox_pt': [10, 10, 100, 30]})
        items.append(dict(entity_type='support', entity_label=label, field_key='support.drawing_label',
                          raw_value=quote, normalized_value=quote, unit=None, evidence_refs=[ref],
                          source_page=page['page'], normalization='verbatim', rationale='Метка в PDF'))
    discovery['extracted_sha256'] = _digest(doc)
    discovery['covered_evidence_ids'] = [r['evidence_id'] for r in records_for_discovery(doc)]
    facts, bindings, review = prepare_completion(doc, metadata, profile, sheet='ВЛ-0,4кВ', discovery=discovery)
    facts, bindings, review = apply_semantic_mapping(
        doc, facts, bindings, review, profile, semantic_artifact(profile, doc, items))
    labels = {f['normalized_value'] for f in facts['facts'] if f['field_key'] == 'support.drawing_label'}
    assert labels == {'№108', '№108/1', '№108/2'}
    assert any(x['item']['entity_label'] == '№999' for x in review['semantic_mapping']['rejected_items'])


def test_same_local_number_on_two_lines_and_capacity_do_not_overwrite_rows():
    doc, metadata, profile, discovery = inputs()
    page = next(p for p in doc['pages'] if p['native_text']['status'] == 'usable')
    blocks = page['native_text']['blocks']

    def append(text):
        ref = f'p{page["page"]}:native_text:{len(blocks)}'
        blocks.append({'text': text, 'bbox_pt': [10, 10, 100, 30]})
        return ref

    discovery['items'][0].update(raw_value='ВЛ 0,4 кВ Л.77', evidence_refs=[append('ВЛ 0,4 кВ Л.77')])
    cases = [(f'№{n}', f'Опора №{n} ВЛ 0,4 кВ Л.77') for n in range(101, 107)]
    cases += [('No101', 'Опора N°101 ВЛ 10 кВ Л.77'),
              ('№108', 'Опора №108 ВЛ 0,4 кВ Л.77 и ВЛ 10 кВ Л.77'),
              ('№109', 'Существующая опора №109 ВЛ 0,4 кВ Л.77'),
              ('N°109', 'Проектируемая опора №109 ВЛ 0,4 кВ Л.77')]
    items = [dict(entity_type='support', entity_label=label, field_key='support.drawing_label',
                  raw_value=quote, normalized_value=quote, unit=None, evidence_refs=[append(quote)],
                  source_page=page['page'], normalization='verbatim', rationale='Метка в PDF')
             for label, quote in cases]
    discovery['extracted_sha256'] = _digest(doc)
    discovery['covered_evidence_ids'] = [r['evidence_id'] for r in records_for_discovery(doc)]
    facts, bindings, review = prepare_completion(doc, metadata, profile, sheet='ВЛ-0,4кВ', discovery=discovery)
    facts, bindings, review = apply_semantic_mapping(
        doc, facts, bindings, review, profile, semantic_artifact(profile, doc, items))
    semantic = review['semantic_mapping']
    same_number = [s for s in semantic['support_admissions'] if s['label'] == '№101']
    assert len({s['entity_id'] for s in same_number}) == 2
    assert {s['parent_status'] for s in same_number} == {'primary', 'other_line'}
    assert next(s for s in same_number if s['parent_status'] == 'other_line')['row'] is None
    assert len(semantic['row_capacity']) == 2
    assert all(s['reason'] == 'ROW_CAPACITY_EXCEEDED' for s in semantic['row_capacity'])
    assert {r['reason'] for r in semantic['rejected_items']} >= {'support_parent_line_conflict', 'support_existence_role_conflict'}
    assert len({r['row'] for r in review['rows']}) == len(review['rows'])


def test_semantic_mapping_fills_allowed_cells_and_rejects_unquoted_values():
    doc, metadata, profile, discovery = inputs()
    native = next(p for p in doc['pages'] if p['native_text']['status'] == 'usable')
    index = len(native['native_text']['blocks'])
    native['native_text']['blocks'].append(
        {'text': 'Щит учета НКУ-ЩУ-3-5 1 шт', 'bbox_pt': [10, 90, 300, 110]})
    discovery['extracted_sha256'] = _digest(doc)
    discovery['covered_evidence_ids'] = [r['evidence_id'] for r in records_for_discovery(doc)]
    facts, bindings, review = prepare_completion(
        doc, metadata, profile, sheet='ВЛ-0,4кВ', discovery=discovery)
    block_ref = f'p{native["page"]}:native_text:{index}'
    artifact = semantic_artifact(profile, doc, [
        {'entity_type': 'project', 'entity_label': None,
         'field_key': 'project.branch', 'raw_value': 'Приволжские электрические сети',
         'normalized_value': 'Приволжские электрические сети', 'unit': None,
         'evidence_refs': ['p4:native_text:5'], 'source_page': 4,
         'normalization': 'substring',
         'rationale': 'Филиал прямо назван в реквизитах задания.', 'parent_entity_label': None},
        {'entity_type': 'line', 'entity_label': None,
         'field_key': 'length.route_km', 'raw_value': '0,105', 'normalized_value': '0.105',
         'unit': 'км', 'evidence_refs': ['p4:native_text:8'], 'source_page': 4,
         'normalization': 'numeric',
         'rationale': 'Строительная длина участка указана в задании.', 'parent_entity_label': None},
        {'entity_type': 'equipment', 'entity_label': 'ВЩУ 0,4 кВ',
         'field_key': 'equipment.name', 'raw_value': 'Щит учета',
         'normalized_value': 'Щит учета', 'unit': None,
         'evidence_refs': [block_ref], 'source_page': native['page'],
         'normalization': 'verbatim',
         'rationale': 'Наименование оборудования указано в спецификации.',
         'parent_entity_label': None},
        {'entity_type': 'equipment', 'entity_label': 'НКУ-ЩУ-3-5',
         'field_key': 'equipment.mark', 'raw_value': 'НКУ-ЩУ-3-5',
         'normalized_value': 'НКУ-ЩУ-3-5', 'unit': None,
         'evidence_refs': [block_ref], 'source_page': native['page'],
         'normalization': 'verbatim',
         'rationale': 'Марка оборудования указана в спецификации.',
         'parent_entity_label': None},
    ])
    facts, bindings, review = apply_semantic_mapping(
        doc, facts, bindings, review, profile, artifact)
    mapped = map_structured_facts(facts, profile, bindings=bindings['bindings'],
                                 row_entities=bindings['row_entities'])
    by_cell = {write['cell']: write for write in mapped['writes']}
    assert by_cell['C4']['value'] == 'Приволжские электрические сети'
    assert by_cell['AB5']['value'] == '0.105'
    assert by_cell['O6']['value'] == 'Щит учета'
    assert by_cell['P6']['value'] == 'НКУ-ЩУ-3-5'
    assert by_cell['A4']['value'] == 1
    assert by_cell['F4']['value'] == 'Капитальное строительство'
    assert by_cell['G4']['value'] == 'Строительство ВЛ 0,4 кВ Л.1 СТП - 80188'
    assert by_cell['I4']['value'] == 'Линия'
    assert review['semantic_mapping']['selections']
    assert review['semantic_mapping']['equipment_rows'] == {'ВЩУ': 6}

    bad = copy.deepcopy(artifact)
    bad['items'][0]['raw_value'] = 'Приволжские сети'
    bad['items'][0]['normalized_value'] = 'Приволжские сети'
    with pytest.raises(ValueError, match='raw_quotation_absent'):
        validate_semantic_result(
            {'items': bad['items'], 'questions': []}, records_for_discovery(doc),
            {'known_supports': [], 'field_catalog': field_catalog(profile, 'ВЛ-0,4кВ')},
            profile, 'ВЛ-0,4кВ')


def test_semantic_numeric_quotes_may_be_prose_with_explicit_unit():
    doc, _, profile, _ = inputs()
    context = {'known_supports': [], 'field_catalog': field_catalog(profile, 'ВЛ-0,4кВ')}
    result = validate_semantic_result({'items': [
        {'entity_type': 'project', 'entity_label': None,
         'field_key': 'project.voltage_level_kv',
         'raw_value': 'уровень напряжения 0.23 кВ', 'normalized_value': '0.23',
         'unit': 'кВ', 'evidence_refs': ['p4:native_text:7'], 'source_page': 4,
         'normalization': 'numeric', 'rationale': 'Напряжение прямо указано в ТЭП.',
         'parent_entity_label': None},
        {'entity_type': 'line', 'entity_label': None,
         'field_key': 'length.route_km',
         'raw_value': 'протяженностью 0,105 км', 'normalized_value': '0.105',
         'unit': 'км', 'evidence_refs': ['p4:native_text:8'], 'source_page': 4,
         'normalization': 'numeric', 'rationale': 'Строительная длина указана в задании.',
         'parent_entity_label': None},
    ], 'questions': []}, records_for_discovery(doc), context, profile, 'ВЛ-0,4кВ')
    assert [item['normalized_value'] for item in result['items']] == ['0.23', '0.105']


def test_semantic_adapter_preserves_an_existing_present_value():
    doc, metadata, profile, discovery = inputs()
    facts, bindings, review = prepare_completion(
        doc, metadata, profile, sheet='ВЛ-0,4кВ', discovery=discovery)
    existing = next(f for f in facts['facts'] if f['field_key'] == 'line.name')
    assert existing['status'] == 'present'
    artifact = semantic_artifact(profile, doc, [
        {'entity_type': 'line', 'entity_label': None,
         'field_key': 'line.name', 'raw_value': 'Приволжские электрические сети',
         'normalized_value': 'Приволжские электрические сети', 'unit': None,
         'evidence_refs': ['p4:native_text:5'], 'source_page': 4,
         'normalization': 'substring',
         'rationale': 'Проверка отказа от перезаписи уже подтверждённого поля.',
         'parent_entity_label': None},
    ])
    facts, bindings, review = apply_semantic_mapping(
        doc, facts, bindings, review, profile, artifact)
    fact = next(f for f in facts['facts'] if f['field_key'] == 'line.name')
    assert fact['status'] == 'present'
    assert fact['normalized_value'] == existing['normalized_value']
    assert review['semantic_mapping']['rejected_items'][0]['reason'] == 'existing_present_value_preserved'


def test_semantic_cli_replay_and_complete_flag(tmp_path):
    import contextlib
    import io
    from ai36_pdf.cli import main

    doc, metadata, profile, discovery = inputs()
    native = next(p for p in doc['pages'] if p['native_text']['status'] == 'usable')
    index = len(native['native_text']['blocks'])
    native['native_text']['blocks'].append(
        {'text': 'Щит учета НКУ-ЩУ-3-5 1 шт', 'bbox_pt': [10, 90, 300, 110]})
    discovery['extracted_sha256'] = _digest(doc)
    discovery['covered_evidence_ids'] = [r['evidence_id'] for r in records_for_discovery(doc)]
    extracted_path = tmp_path / 'extracted.json'
    discovery_path = tmp_path / 'discovery.json'
    response_path = tmp_path / 'response.json'
    semantic_path = tmp_path / 'semantic.json'
    filled = tmp_path / 'filled.xlsx'
    extracted_path.write_text(json.dumps(doc, ensure_ascii=False))
    discovery_path.write_text(json.dumps(discovery, ensure_ascii=False))
    block_ref = f'p{native["page"]}:native_text:{index}'
    response = {'items': [
        {'entity_type': 'project', 'entity_label': None,
         'field_key': 'project.branch', 'raw_value': 'Приволжские электрические сети',
         'normalized_value': 'Приволжские электрические сети', 'unit': None,
         'evidence_refs': ['p4:native_text:5'], 'source_page': 4,
         'normalization': 'substring', 'rationale': 'Филиал назван в задании.',
         'parent_entity_label': None},
        {'entity_type': 'equipment', 'entity_label': 'ВЩУ',
         'field_key': 'equipment.mark', 'raw_value': 'НКУ-ЩУ-3-5',
         'normalized_value': 'НКУ-ЩУ-3-5', 'unit': None,
         'evidence_refs': [block_ref], 'source_page': native['page'],
         'normalization': 'verbatim', 'rationale': 'Марка указана в спецификации.',
         'parent_entity_label': None},
    ], 'questions': []}
    response_path.write_text(json.dumps(response, ensure_ascii=False))
    with contextlib.redirect_stdout(io.StringIO()):
        assert main([
            'semantic-map', str(extracted_path), '--profile',
            str(ROOT / 'artifacts/templates/canonical_template_profile.v7.json'),
            '--discovery', str(discovery_path), '--output', str(semantic_path),
            '--response', str(response_path), '--offline']) == 0
    assert json.loads(semantic_path.read_text())['provider'] == 'replay'
    with contextlib.redirect_stdout(io.StringIO()):
        assert main([
            'complete', str(extracted_path), '--metadata',
            str(ROOT / 'artifacts/aisks/ilyin_pd7117118.v1/project_metadata.json'),
            '--profile', str(ROOT / 'artifacts/templates/canonical_template_profile.v7.json'),
            '--template', str(ROOT / 'artifacts/templates/canonical_blank.v7.xlsx'),
            '--sheet', 'ВЛ-0,4кВ', '--output', str(filled),
            '--discovery', str(discovery_path),
            '--semantic-mapping', str(semantic_path), '--no-review-workbook']) == 0
    trace = json.loads(filled.with_suffix('.mapping_trace.json').read_text())
    cells = {entry['cell']: entry['value'] for entry in trace['entries']}
    assert cells['C4'] == 'Приволжские электрические сети'
    assert cells['P6'] == 'НКУ-ЩУ-3-5'


def test_semantic_mapping_never_edits_forbidden_cells():
    doc, metadata, profile, discovery = inputs()
    facts, bindings, review = prepare_completion(
        doc, metadata, profile, sheet='ВЛ-0,4кВ', discovery=discovery)
    artifact = semantic_artifact(profile, doc, [
        {'entity_type': 'support', 'entity_label': '№1',
         'field_key': 'support.plan_mark', 'raw_value': 'СВ-95-3',
         'normalized_value': 'СВ-95-3', 'unit': None,
         'evidence_refs': ['p4:native_text:8'], 'source_page': 4,
         'normalization': 'substring',
         'rationale': 'Марка опоры указана в задании.', 'parent_entity_label': None},
    ])
    # The ilyin discovery has no support row, so the proposal must be rejected,
    # never create a row or write a guessed cell.
    facts, bindings, review = apply_semantic_mapping(
        doc, facts, bindings, review, profile, artifact)
    assert not any(w['field_key'] == 'support.plan_mark'
                   for w in map_structured_facts(facts, profile, bindings=bindings['bindings'],
                                                 row_entities=bindings['row_entities'])['writes'])
    assert review['semantic_mapping']['rejected_items']
