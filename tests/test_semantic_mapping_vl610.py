"""ВЛ-6-10кВ sheet: sheet-scoped catalog, merged row plan and material slots.

The fixture is a small real extracted document; the targeted sheet is the
registered canonical v10 profile, whose ВЛ-6-10кВ sheet has its own merged
blocks and its own material columns. No value is taken from a filled example.
"""
import copy
import json
from pathlib import Path

import pytest

from ai36_pdf.completion import prepare_completion
from ai36_pdf.discovery import VERSION, records_for_discovery
from ai36_pdf.llm_batch import _digest
from ai36_pdf.mapping import map_structured_facts
from ai36_pdf.material_bindings import material_target
from ai36_pdf.metadata import load_project_metadata
from ai36_pdf.semantic_mapping import (
    FIELD_TARGETS,
    PROMPT_VERSION,
    apply_semantic_mapping,
    field_catalog,
    validate_semantic_result,
)
from fixture_gate import require

ROOT = Path(__file__).resolve().parents[1]
SHEET = 'ВЛ-6-10кВ'


def inputs():
    root = require('artifacts/aisks/ilyin_pd7117118.v1')
    doc = json.loads((root / 'full_ocr/extracted_document.json').read_text())
    metadata = load_project_metadata(root / 'project_metadata.json',
                                     expected_document_sha256=doc['document']['sha256'])
    profile = json.loads((ROOT / 'artifacts/templates/canonical_template_profile.v10.json').read_text())
    native = next(p for p in doc['pages'] if p['native_text']['status'] == 'usable')
    index = len(native['native_text']['blocks'])
    native['native_text']['blocks'].extend([
        {'text': 'Опора №108 существующая ВЛ-10кВ ф.01 ПС Чулпаново', 'bbox_pt': [10, 10, 200, 30]},
        {'text': 'Опора №155 существующая ВЛ-10кВ ф.01 ПС Чулпаново', 'bbox_pt': [10, 40, 200, 60]},
    ])
    prefix = f'p{native["page"]}:native_text:'
    records = records_for_discovery(doc)

    artifact = {
        'schema_version': '1.0.0', 'endpoint': None, 'rejected_items': [],
        'request_hashes': ['b' * 64],
        'covered_evidence_ids': [r['evidence_id'] for r in records],
        'source_document_sha256': doc['document']['sha256'],
        'extracted_sha256': _digest(doc),
        'prompt_version': VERSION, 'provider': 'offline-test', 'model': 'offline-test',
        'items': [
            {'entity_type': 'line', 'entity_label': None, 'existing': 'unknown',
             'field_key': 'line.name', 'raw_value': 'ВЛ-10кВ ф.01 ПС Чулпаново',
             'unit': None, 'evidence_refs': [prefix + str(index)]},
            {'entity_type': 'support', 'entity_label': '№108', 'existing': 'existing',
             'field_key': 'support.drawing_label', 'raw_value': '№108', 'unit': None,
             'evidence_refs': [prefix + str(index)]},
            {'entity_type': 'support', 'entity_label': '№155', 'existing': 'existing',
             'field_key': 'support.drawing_label', 'raw_value': '№155', 'unit': None,
             'evidence_refs': [prefix + str(index + 1)]},
        ],
        'questions': [],
    }
    return doc, metadata, profile, artifact


def semantic_artifact(profile, doc, items):
    return {
        'schema_version': '1.0.0', 'source_document_sha256': doc['document']['sha256'],
        'extracted_sha256': _digest(doc), 'profile_sha256': _digest(profile),
        'profile_id': profile['profile_id'], 'sheet': SHEET,
        'provider': 'replay', 'model': 'offline-semantic-test',
        'prompt_version': PROMPT_VERSION, 'items': items, 'questions': [],
        'rejected_items': [],
    }


def test_field_catalog_is_sheet_scoped_and_uses_registered_material_slots():
    _, _, profile, _ = inputs()
    catalog = {(entry['entity_type'], entry['field_key']): entry
               for entry in field_catalog(profile, SHEET)}
    traverse = catalog['support', 'material.traverse.1.mark']
    assert traverse['columns'] == {'mark': 'AD', 'quantity': 'AE'}
    contact = catalog['support', 'material.contact.1.mark']
    assert contact['columns'] == {'mark': 'AN', 'quantity': 'AO'}
    assert catalog['support', 'material.insulator.1.mark']['columns'] == {'mark': 'AR', 'quantity': 'AS'}
    assert ('equipment', 'material.fastening.1.mark') not in catalog
    assert catalog['project', 'project.ice_district_new']['column'] == 'AV'
    assert catalog['project', 'project.wind_district_new']['column'] == 'AW'
    # The existing-object climate columns stay on this sheet's L/M, and the
    # ВЛ-0,4кВ catalog is not polluted with material slots.
    assert catalog['project', 'project.ice_district']['column'] == 'L'
    o4 = field_catalog(profile, 'ВЛ-0,4кВ')
    assert not any(entry['field_key'].startswith('material.') for entry in o4)
    assert not any(entry['field_key'].endswith('_new') for entry in o4)


def test_land_category_is_not_a_section_description():
    doc, _, profile, _ = inputs()
    native = next(p for p in doc['pages'] if p['native_text']['status'] == 'usable')
    text = 'Проектируемая Вл-10кВ проходит по землям сельхоз назначения'
    if all(block['text'] != text for block in native['native_text']['blocks']):
        native['native_text']['blocks'].append({'text': text, 'bbox_pt': [10, 10, 400, 30]})
    index = next(i for i, block in enumerate(native['native_text']['blocks'])
                 if block['text'] == text)
    context = {'known_supports': [], 'field_catalog': field_catalog(profile, SHEET),
               'sheet': SHEET}
    item = {'entity_type': 'line', 'entity_label': None,
            'field_key': 'line.route_description',
            'raw_value': text, 'normalized_value': text,
            'unit': None, 'evidence_refs': [f'p{native["page"]}:native_text:{index}'],
            'source_page': native['page'], 'normalization': 'verbatim',
            'rationale': 'Категория земель, а не описание участка.',
            'parent_entity_label': None}
    with pytest.raises(ValueError, match='land_category_is_not_a_section_description'):
        validate_semantic_result({'items': [item], 'questions': []},
                                 records_for_discovery(doc), context, profile, SHEET)


def test_vl04_catalog_is_unchanged_by_the_second_sheet():
    _, _, profile, _ = inputs()
    keys = {entry['field_key'] for entry in field_catalog(profile, 'ВЛ-0,4кВ')}
    assert keys == set(FIELD_TARGETS)


def test_material_target_reads_full_header_path_categories():
    _, _, profile, _ = inputs()
    sheet_profile = profile['sheets'][SHEET]
    fastening = material_target('material.fastening.1.mark', sheet_profile)
    insulator = material_target('material.insulator.1.quantity', sheet_profile)
    guys = material_target('material.guys.1.mark', sheet_profile)
    assert fastening is not None and fastening[0] == 'AP'
    assert insulator is not None and insulator[0] == 'AS'
    assert guys is not None and guys[0] == 'AT'


def test_rows_follow_registered_merged_support_and_conductor_blocks():
    doc, metadata, profile, discovery = inputs()
    facts, bindings, review = prepare_completion(
        doc, metadata, profile, sheet=SHEET, discovery=discovery)
    rows = {row['row']: row['entity_id'] for row in review['rows']}
    assert rows[4] == 'line:1'
    assert rows[5] == 'line:1'
    supports = [row for row in review['rows'] if row['entity_id'].startswith('support:')]
    assert [row['row'] for row in supports] == [13, 29]
    mapped = map_structured_facts(facts, profile, bindings=bindings['bindings'],
                                  row_entities=bindings['row_entities'])
    allowed = set(profile['sheets'][SHEET]['allowed_write_cells'])
    cells = {write['cell'] for write in mapped['writes']}
    assert {'O13', 'O29'} <= cells
    assert cells <= allowed


def test_material_mark_and_quantity_land_on_the_support_row_with_provenance():
    doc, metadata, profile, discovery = inputs()
    facts, bindings, review = prepare_completion(
        doc, metadata, profile, sheet=SHEET, discovery=discovery)
    block = 'p{}:native_text:{}'.format(
        next(p for p in doc['pages'] if p['native_text']['status'] == 'usable')['page'],
        len(next(p for p in doc['pages'] if p['native_text']['status'] == 'usable')['native_text']['blocks']) - 2)
    artifact = semantic_artifact(profile, doc, [
        {'entity_type': 'support', 'entity_label': '№108',
         'field_key': 'material.traverse.1.mark', 'raw_value': 'Опора №108',
         'normalized_value': 'Опора №108', 'unit': None,
         'evidence_refs': [block], 'source_page': 4, 'normalization': 'substring',
         'rationale': 'Строка опоры подтверждает материал.', 'parent_entity_label': None},
        {'entity_type': 'support', 'entity_label': '№108',
         'field_key': 'material.traverse.1.quantity', 'raw_value': '108',
         'normalized_value': '108', 'unit': 'шт',
         'evidence_refs': [block], 'source_page': 4, 'normalization': 'numeric',
         'rationale': 'Количество подтверждено той же строкой.', 'parent_entity_label': None},
    ])
    facts, bindings, review = apply_semantic_mapping(doc, facts, bindings, review, profile, artifact)
    mapped = map_structured_facts(facts, profile, bindings=bindings['bindings'],
                                  row_entities=bindings['row_entities'])
    by_cell = {write['cell']: write for write in mapped['writes']}
    trace = {entry['cell']: entry for entry in mapped['mapping_trace']}
    assert by_cell['AD13']['value'] == 'Опора №108'
    assert by_cell['AE13']['value'] == '108'
    assert trace['AD13']['provenance'][0]['config']['evidence_id'] == block

    # A lone material mark is not exportable: the slot needs both halves.
    lone = semantic_artifact(profile, doc, [artifact['items'][0]])
    facts, bindings, review = prepare_completion(
        doc, metadata, profile, sheet=SHEET, discovery=discovery)
    facts, bindings, review = apply_semantic_mapping(doc, facts, bindings, review, profile, lone)
    mapped = map_structured_facts(facts, profile, bindings=bindings['bindings'],
                                  row_entities=bindings['row_entities'])
    assert not any(write['cell'] == 'AD13' for write in mapped['writes'])
    assert any(issue['code'] == 'INCOMPLETE_MATERIAL_SLOT' for issue in mapped['review_issues'])


def test_material_quantity_requires_pieces_and_stays_inside_this_sheet():
    doc, _, profile, discovery = inputs()
    context = {'known_supports': [{'entity_label': '№108', 'existing': 'existing'}],
               'field_catalog': field_catalog(profile, SHEET), 'sheet': SHEET}
    bad_unit = {'entity_type': 'support', 'entity_label': '№108',
                'field_key': 'material.traverse.1.quantity', 'raw_value': '108',
                'normalized_value': '108', 'unit': 'м', 'evidence_refs': ['p4:native_text:6'],
                'source_page': 4, 'normalization': 'numeric',
                'rationale': 'Единица не является штукой.', 'parent_entity_label': None}
    with pytest.raises(ValueError, match='material_quantity_unit_required'):
        validate_semantic_result({'items': [bad_unit], 'questions': []},
                                 records_for_discovery(doc), context, profile, SHEET)
    # A quantity quoted from a table row that never names the support cannot
    # prove which column it belongs to, so the slot stays unwritten.
    bare = {'entity_type': 'support', 'entity_label': '№108',
            'field_key': 'material.traverse.1.mark', 'raw_value': 'траверс',
            'normalized_value': 'траверс', 'unit': None,
            'evidence_refs': ['p4:native_text:6'], 'source_page': 4,
            'normalization': 'substring',
            'rationale': 'Строка таблицы без локальной метки опоры.',
            'parent_entity_label': None}
    with pytest.raises(ValueError, match='material_parent_label_absent_from_citation'):
        validate_semantic_result({'items': [bare], 'questions': []},
                                 records_for_discovery(doc), context, profile, SHEET)


def test_equipment_uses_registered_merged_anchor_slots():
    doc, metadata, profile, discovery = inputs()
    block = 'p4:native_text:5'
    artifact = semantic_artifact(profile, doc, [
        {'entity_type': 'equipment', 'entity_label': 'Реклоузер',
         'field_key': 'equipment.kind', 'raw_value': 'Приволжские',
         'normalized_value': 'Приволжские', 'unit': None,
         'evidence_refs': [block], 'source_page': 4, 'normalization': 'substring',
         'rationale': 'Объект оборудования назван в документе.', 'parent_entity_label': None},
        {'entity_type': 'equipment', 'entity_label': 'Разъединитель',
         'field_key': 'equipment.kind', 'raw_value': 'электрические',
         'normalized_value': 'электрические', 'unit': None,
         'evidence_refs': [block], 'source_page': 4, 'normalization': 'substring',
         'rationale': 'Второй объект оборудования назван в документе.', 'parent_entity_label': None},
    ])
    facts, bindings, review = prepare_completion(
        doc, metadata, profile, sheet=SHEET, discovery=discovery)
    facts, bindings, review = apply_semantic_mapping(doc, facts, bindings, review, profile, artifact)
    assert review['semantic_mapping']['equipment_rows'] == {'Реклоузер': 6, 'Разъединитель': 12}


def test_semantic_support_label_establishes_a_planned_row_when_discovery_cannot():
    doc, metadata, profile, discovery = inputs()
    # Discovery keeps only the primary line: the support identities below are
    # OCR-only in a scanned project and therefore stay review_required.
    discovery['items'] = [discovery['items'][0]]
    facts, bindings, review = prepare_completion(
        doc, metadata, profile, sheet=SHEET, discovery=discovery)
    assert not any(row['entity_id'].startswith('support:') for row in review['rows'])
    native = next(p for p in doc['pages'] if p['native_text']['status'] == 'usable')
    index = next(i for i, block in enumerate(native['native_text']['blocks'])
                 if 'Опора №108 существующая' in block['text'])
    block = f'p{native["page"]}:native_text:{index}'
    artifact = semantic_artifact(profile, doc, [
        {'entity_type': 'support', 'entity_label': '№108',
         'field_key': 'support.drawing_label', 'raw_value': '№108',
         'normalized_value': '№108', 'unit': None,
         'evidence_refs': [block], 'source_page': native['page'], 'normalization': 'verbatim',
         'rationale': 'Локальная метка опоры приведена дословно.', 'parent_entity_label': None},
        {'entity_type': 'support', 'entity_label': '№108',
         'field_key': 'support.plan_mark', 'raw_value': 'существующая',
         'normalized_value': 'существующая', 'unit': None,
         'evidence_refs': [block], 'source_page': native['page'], 'normalization': 'substring',
         'rationale': 'Марка опоры следует из той же строки.', 'parent_entity_label': None},
    ])
    facts, bindings, review = apply_semantic_mapping(doc, facts, bindings, review, profile, artifact)
    support_rows = [row for row in review['rows'] if row['entity_id'].startswith('support:')]
    assert [row['row'] for row in support_rows] == [13]
    mapped = map_structured_facts(facts, profile, bindings=bindings['bindings'],
                                  row_entities=bindings['row_entities'])
    cells = {write['cell'] for write in mapped['writes']}
    assert {'N13', 'O13', 'P13'} <= cells
    support_entity = support_rows[0]['entity_id']
    assert bindings['row_entities'][SHEET]['13'] == support_entity
    assert next(f for f in facts['facts'] if f['field_key'] == 'support.object_kind'
                and f['entity_id'] == support_entity)['normalized_value'] == 'опора'


@pytest.mark.parametrize('independent', [False, True])
def test_work_scope_preferred_over_project_title_and_route_is_not_wire_length(independent):
    doc, metadata, profile, discovery = inputs()
    native = next(p for p in doc['pages'] if p['native_text']['status'] == 'usable')
    index = len(native['native_text']['blocks'])
    native['native_text']['blocks'].extend([
        {'text': 'Реконструкция ВЛ-10кВ ф.01 ПС Чулпаново', 'bbox_pt': [10, 10, 400, 30]},
        {'text': 'Строительно-монтажные работы ВЛ 10 кВ ф.01', 'bbox_pt': [10, 40, 400, 60]},
        {'text': ('Строительная длина: 0.043kM' if independent else 'СИП-3 3x(1x70), L=0.043kM.') + ' ВЛ-10кВ ф.01 ПС Чулпаново', 'bbox_pt': [10, 70, 400, 90]},
        {'text': 'Монтаж провода СИП-3: 0.043kM ВЛ-10кВ ф.01 ПС Чулпаново', 'bbox_pt': [10, 100, 400, 120]},
    ])
    prefix = f'p{native["page"]}:native_text:'
    page = native['page']
    discovery['extracted_sha256'] = _digest(doc)
    discovery['covered_evidence_ids'] = [r['evidence_id'] for r in records_for_discovery(doc)]
    discovery['items'] = [{**discovery['items'][0], 'raw_value': 'ВЛ-10кВ ф.01 ПС Чулпаново',
                           'evidence_refs': [prefix + str(index)]}]
    artifact = semantic_artifact(profile, doc, [
        {'entity_type': 'project', 'entity_label': None,
         'field_key': 'project.technical_solutions',
         'raw_value': 'Реконструкция ВЛ-10кВ ф.01 ПС Чулпаново',
         'normalized_value': 'Реконструкция ВЛ-10кВ ф.01 ПС Чулпаново', 'unit': None,
         'evidence_refs': [prefix + str(index)], 'source_page': page,
         'normalization': 'verbatim', 'rationale': 'Название проекта.',
         'parent_entity_label': None},
        {'entity_type': 'project', 'entity_label': None,
         'field_key': 'project.technical_solutions',
         'raw_value': 'Строительно-монтажные работы ВЛ 10 кВ ф.01',
         'normalized_value': 'Строительно-монтажные работы ВЛ 10 кВ ф.01', 'unit': None,
         'evidence_refs': [prefix + str(index + 1)], 'source_page': page,
         'normalization': 'verbatim', 'rationale': 'Заголовок раздела СМР.',
         'parent_entity_label': None},
        {'entity_type': 'line', 'entity_label': None, 'field_key': 'length.route_km',
         'raw_value': '0.043kM', 'normalized_value': '0.043', 'unit': 'kM',
         'evidence_refs': [prefix + str(index + 2)], 'source_page': page,
         'normalization': 'numeric', 'rationale': 'Длина трассы по плану.',
         'parent_entity_label': None},
        {'entity_type': 'line', 'entity_label': None, 'field_key': 'length.wire_km',
         'raw_value': '0.043kM', 'normalized_value': '0.043', 'unit': 'kM',
         'evidence_refs': [prefix + str(index + (3 if independent else 2))], 'source_page': page,
         'normalization': 'numeric', 'rationale': 'Та же надпись как длина провода.',
         'parent_entity_label': None},
    ])
    facts, bindings, review = prepare_completion(
        doc, metadata, profile, sheet=SHEET, discovery=discovery)
    facts, bindings, review = apply_semantic_mapping(doc, facts, bindings, review, profile, artifact)
    mapped = map_structured_facts(facts, profile, bindings=bindings['bindings'],
                                  row_entities=bindings['row_entities'])
    cells = {write['cell']: write['value'] for write in mapped['writes']}
    assert cells['H4'] == 'Строительно-монтажные работы ВЛ 10 кВ ф.01'
    assert cells['AB5'] == '0.043'
    reasons = {entry['reason'] for entry in review['semantic_mapping']['rejected_items']}
    if independent:
        assert cells['AC5'] == '0.043'
    else:
        assert 'AC5' not in cells
        assert 'installed_wire_length_role_unproven' in reasons


@pytest.mark.parametrize(('quote', 'expected', 'reason'), [
    ('Монтаж провода спуска СИП-2 — 7 м, ВЛ 0,4 кВ Л.1 КТП-7070', False, 'installed_wire_length_role_unproven'),
    ('Монтаж провода СИП-2 — 7 м, ВЛ 0,4 кВ Л.1 КТП-7070', True, None),
    ('Монтаж провода СИП-2 от опоры до ВЩУ — 7 м, ВЛ 0,4 кВ Л.1 КТП-7070', False,
     'installed_wire_length_role_unproven'),
])
def test_wire_write_requires_main_conductor_role(quote, expected, reason):
    doc, metadata, profile, discovery = inputs()
    page = next(p for p in doc['pages'] if p['native_text']['status'] == 'usable')
    blocks = page['native_text']['blocks']
    prefix = f'p{page["page"]}:native_text:'
    index = len(blocks)
    primary = 'ВЛ 0,4 кВ Л.1 КТП-7070'
    for text in (primary, quote):
        blocks.append({'text': text, 'bbox_pt': [10, 110, 400, 130]})
    discovery['items'] = [{**discovery['items'][0], 'raw_value': primary,
                           'evidence_refs': [prefix + str(index)]}]
    discovery['extracted_sha256'] = _digest(doc)
    discovery['covered_evidence_ids'] = [r['evidence_id'] for r in records_for_discovery(doc)]
    item = dict(entity_type='line', entity_label=None, field_key='length.wire_km',
                raw_value='7 м', normalized_value='0.007', unit='м',
                evidence_refs=[prefix + str(index + 1)], source_page=page['page'],
                normalization='numeric', rationale='Строка ведомости')
    f, b, r = prepare_completion(doc, metadata, profile, sheet=SHEET, discovery=discovery)
    f, b, r = apply_semantic_mapping(doc, f, b, r, profile, semantic_artifact(profile, doc, [item]))
    mapped = map_structured_facts(f, profile, bindings=b['bindings'], row_entities=b['row_entities'])
    assert any(w['cell'] == 'AC5' and w['value'] == '0.007' for w in mapped['writes']) == expected
    if reason:
        assert any(reason in entry['reason'] for entry in r['semantic_mapping']['rejected_items'])


@pytest.mark.parametrize('stage', ['discovery', 'semantic'])
@pytest.mark.parametrize('include_primary', [False, True])
def test_competing_feeders_block_foreign_and_unscoped_wire(stage, include_primary):
    doc, metadata, profile, discovery = inputs()
    page = next(p for p in doc['pages'] if p['native_text']['status'] == 'usable')
    blocks = page['native_text']['blocks']
    primary = 'ВЛ 0,4 кВ Л.1 КТП-7070'
    foreign = 'ВЛ 0,4 кВ Л.1 КТП-7071'
    def cite(text):
        ref = f'p{page["page"]}:native_text:{len(blocks)}'
        blocks.append({'text': text, 'bbox_pt': [10, 110, 400, 130]})
        return [ref]
    name = {**discovery['items'][0], 'raw_value': primary, 'evidence_refs': cite(primary)}
    mark = {**name, 'field_key': 'conductor.mark', 'raw_value': 'СИП-2 3х25+1х54,6'}
    items = [{**mark, 'evidence_refs': cite(mark['raw_value'] + ' ' + scope)} for scope in (foreign, '')]
    if include_primary:
        items.append({**mark, 'raw_value': 'СИП-2 3х50+1х54,6', 'evidence_refs': cite('СИП-2 3х50+1х54,6 ' + primary)})
    discovery['items'] = [name, *items] if stage == 'discovery' else [name]
    discovery['extracted_sha256'] = _digest(doc)
    discovery['covered_evidence_ids'] = [r['evidence_id'] for r in records_for_discovery(doc)]
    f, b, r = prepare_completion(doc, metadata, profile, sheet=SHEET, discovery=discovery)
    if stage == 'semantic':
        items = [{**{k:v for k,v in item.items() if k != 'existing'},
                  'source_page': page['page'], 'normalized_value': item['raw_value'],
                  'normalization': 'verbatim', 'rationale': 'Марка в строке'} for item in items]
        f, b, r = apply_semantic_mapping(doc, f, b, r, profile, semantic_artifact(profile, doc, items))
    mapped = map_structured_facts(f, profile, bindings=b['bindings'], row_entities=b['row_entities'])
    assert [w['value'] for w in mapped['writes'] if w['cell'] == 'P5'] == (
        ['СИП-2 3х50+1х54,6'] if include_primary else [])
    rejected = r['unresolved_identities'] if stage == 'discovery' else r['semantic_mapping']['rejected_items']
    assert {i['line_scope'] for i in rejected if 'line_scope' in i} == {'other_line', 'unresolved'}


def test_discovery_descent_length_stays_out_of_main_conductor():
    doc, metadata, profile, discovery = inputs()
    page = next(p for p in doc['pages'] if p['native_text']['status'] == 'usable')
    blocks = page['native_text']['blocks']
    ref = f'p{page["page"]}:native_text:{len(blocks)}'
    name = discovery['items'][0]
    quote = f"Провод спуска СИП-2 L=7 м, {name['raw_value']}"
    blocks.append({'text': quote, 'bbox_pt': [10, 110, 400, 130]})
    discovery['items'].append({**name, 'field_key': 'length.wire_km', 'raw_value': '7',
                               'unit': 'м', 'evidence_refs': [ref]})
    discovery['extracted_sha256'] = _digest(doc)
    discovery['covered_evidence_ids'] = [r['evidence_id'] for r in records_for_discovery(doc)]
    f, b, r = prepare_completion(doc, metadata, profile, sheet=SHEET, discovery=discovery)
    mapped = map_structured_facts(f, profile, bindings=b['bindings'], row_entities=b['row_entities'])
    assert not any(w['cell'] == 'AC5' for w in mapped['writes'])
    assert any(i['reason'] == 'installed_wire_length_role_unproven' for i in r['unresolved_identities'])


def test_completion_without_ais_metadata_keeps_project_provisional():
    doc, _, profile, discovery = inputs()
    facts, bindings, review = prepare_completion(
        doc, None, profile, sheet=SHEET, discovery=discovery)
    project = next(entity for entity in facts['entities'] if entity['entity_type'] == 'project')
    assert project['status'] == 'provisional'
    assert project['entity_id'] == 'project:doc:' + doc['document']['sha256']
    assert not any(fact['field_key'] == 'project.object_code' for fact in facts['facts'])
    mapped = map_structured_facts(facts, profile, bindings=bindings['bindings'],
                                  row_entities=bindings['row_entities'])
    assert not any(write['cell'] == 'E4' for write in mapped['writes'])
