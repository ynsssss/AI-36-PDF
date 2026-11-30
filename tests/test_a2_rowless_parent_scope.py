"""A2: rowless entity/parent identities and positive circuit-scope proof.

Astra decision under test:
* a parent is acceptable only as an exactly existing entity, or as an explicit
  unambiguous legacy alias whose circuit scope is positively proven by the
  proposal's own citations;
* a document hash prefix alone never invents an entity;
* a lone local number never identifies an entity, even when exactly one
  candidate carries it and no second line was found;
* a confirmed support keeps its identity even without an Excel row, so a saved
  legacy parent resolves by the registry regardless of its row;
* a descent/branch-wire row never proves the main conductor of the line;
* a literal support range (№99–102) is a span, never an individual label.
"""
import json

import pytest

from ai36_pdf.conductor_scope import (DESCENT_EXCLUSION_REASON, EXCLUSION_REASON, UNPROVEN_REASON,
                                      descent_wire_evidence, review_conductor_scope as review_scope)
from ai36_pdf.discovery import validate_discovery_response
from ai36_pdf.engineering_semantics import validate_engineering_result
from ai36_pdf.material_bindings import plan_material_bindings
from ai36_pdf.semantic_mapping import apply_semantic_mapping, validate_semantic_result
from ai36_pdf.support_identity import (PARENT_STATUSES, EngineeringParentIndex,
                                       drawing_label, legacy_line_marks,
                                       range_endpoint_mentions, support_entity_identity)

from test_semantic_mapping_vl610 import SHEET, inputs, semantic_artifact

DOC_SHA = 'f' * 64
LOCAL7 = f'support:{DOC_SHA[:12]}:local:7'


def engineering_item(parent, ref, description='Изоляторы для опоры №7'):
    return {'mark_raw': None, 'description_raw': description, 'unit_raw': None,
            'quantity_raw': None, 'parent_entity_id': parent, 'scope': 'support',
            'category': None, 'evidence_refs': [ref]}


def scoped_context():
    return {'known_entities': [{'entity_id': LOCAL7, 'kind': 'support', 'label': '№7'}],
            'document_sha256': DOC_SHA,
            'entity_lines': {LOCAL7: 'line:1'},
            'line_marks': {'line:1': [('0.4', 'вл', 'л', '2', 'ктп', '468')]}}


def engineering_evidence(text):
    return [{'evidence_id': 'p1:native_text:0', 'text': text}]


# --- identity grammar ------------------------------------------------------

@pytest.mark.parametrize('entity_id,granularity,number', [
    ('support:7', 'document', '7'),
    ('support:plan:7', 'plan', '7'),
    ('support:existing:7', 'existing', '7'),
    (LOCAL7, 'local', '7'),
    (f'support:{DOC_SHA[:12]}:semantic:p3:7', 'semantic', '7'),
])
def test_support_entity_identity_parses_registered_forms(entity_id, granularity, number):
    identity = support_entity_identity(entity_id)
    assert identity is not None
    assert identity['entity_id'] == entity_id
    assert identity['granularity'] == granularity
    assert identity['number'] == number
    assert identity['document'] == (DOC_SHA[:12] if granularity in ('local', 'semantic') else None)
    assert identity['scope'] == ('p3' if granularity == 'semantic' else None)


@pytest.mark.parametrize('entity_id', ['7', 'support:', 'support: 7 ', 'support:7.5',
                                       'support:xyz:local:7', 'support::7', 'опора:7'])
def test_support_entity_identity_rejects_malformed_ids(entity_id):
    assert support_entity_identity(entity_id) is None


def test_drawing_label_is_the_canonical_export_spelling():
    assert drawing_label('7') == '№7'
    assert drawing_label(None) is None


# --- parent index ----------------------------------------------------------

def test_parent_index_accepts_an_exactly_known_entity():
    index = EngineeringParentIndex(scoped_context()['known_entities'], DOC_SHA)
    assert index.resolve(LOCAL7)['status'] == 'known'
    assert PARENT_STATUSES == {'known', 'alias'}


def test_parent_index_never_invents_an_entity_from_a_hash_prefix():
    index = EngineeringParentIndex(scoped_context()['known_entities'], DOC_SHA)
    invented = index.resolve(f'support:{DOC_SHA[:12]}:local:44')
    assert invented['status'] == 'document_scoped'
    assert invented['status'] not in PARENT_STATUSES
    assert invented['canonical'] is None


def test_parent_index_rejects_foreign_document_and_malformed_ids():
    index = EngineeringParentIndex(scoped_context()['known_entities'], DOC_SHA)
    assert index.resolve('support:aaaaaaaaaaaa:local:7')['status'] == 'foreign_document'
    assert index.resolve('7')['status'] == 'invalid'
    assert index.resolve('support:abc:local:7')['status'] == 'invalid'


def test_alias_requires_a_proven_circuit_scope():
    index = EngineeringParentIndex(scoped_context()['known_entities'], DOC_SHA,
                                   entity_lines=scoped_context()['entity_lines'],
                                   line_marks=scoped_context()['line_marks'])
    proven = frozenset({('0.4', 'вл', 'л', '2', 'ктп', '468')})
    # A lone local number never identifies an entity, even with one candidate.
    assert index.resolve('support:7')['status'] == 'unproven'
    assert index.resolve('support:plan:7', proven) == {
        'proposed': 'support:plan:7', 'status': 'alias', 'canonical': LOCAL7,
        'reason': 'same_local_number_proven_within_cited_circuit_scope'}
    # A cited rival circuit does not prove this entity.
    assert index.resolve('support:7', frozenset({('0.4', 'вл', 'л', '5', 'ктп', '468')}))['status'] == 'unproven'
    # Without the candidate's own proven line there is no proof at all.
    bare = EngineeringParentIndex(scoped_context()['known_entities'], DOC_SHA)
    assert bare.resolve('support:7', proven)['status'] == 'unproven'


def test_alias_stays_ambiguous_when_two_lines_share_the_number():
    second = f'support:{DOC_SHA[:12]}:semantic:p2:7'
    context = scoped_context()
    context['known_entities'].append({'entity_id': second, 'kind': 'support', 'label': '№7'})
    index = EngineeringParentIndex(context['known_entities'], DOC_SHA,
                                  entity_lines=context['entity_lines'],
                                  line_marks=context['line_marks'])
    assert index.resolve('support:7', frozenset({('0.4', 'вл', 'л', '2', 'ктп', '468')}))['status'] == 'ambiguous'


# --- engineering validator -------------------------------------------------

def test_validator_accepts_known_parent_and_keeps_it_verbatim():
    response = {'items': [engineering_item(LOCAL7, 'p1:native_text:0')], 'questions': []}
    validated = validate_engineering_result(
        response, engineering_evidence('Изоляторы для опоры №7 ВЛ 0,4 кВ Л.2 КТП-468'),
        scoped_context())
    assert validated['items'][0]['parent_entity_id'] == LOCAL7


def test_validator_accepts_a_legacy_alias_only_with_cited_scope_proof():
    evidence = engineering_evidence('Изоляторы для опоры №7 ВЛ 0,4 кВ Л.2 КТП-468')
    item = engineering_item('support:7', 'p1:native_text:0')
    validated = validate_engineering_result({'items': [item], 'questions': []}, evidence,
                                            scoped_context())
    assert validated['items'][0]['parent_entity_id'] == 'support:7'
    # The same legacy alias without a circuit citation stays unacceptable:
    # a lone local number never identifies an entity.
    with pytest.raises(ValueError, match='invalid parent'):
        validate_engineering_result({'items': [item], 'questions': []},
                                    engineering_evidence('Изоляторы для опоры №7'),
                                    scoped_context())
    # Without the candidate's own proven line there is no proof at all.
    context = scoped_context()
    context['entity_lines'] = {}
    with pytest.raises(ValueError, match='invalid parent'):
        validate_engineering_result({'items': [item], 'questions': []},
                                    evidence, context)


def test_validator_rejects_invented_hash_prefixed_parents():
    invented = engineering_item(f'support:{DOC_SHA[:12]}:local:44', 'p1:native_text:0')
    with pytest.raises(ValueError, match='invalid parent'):
        validate_engineering_result({'items': [invented], 'questions': []},
                                    engineering_evidence('Изоляторы для опоры №7 ВЛ 0,4 кВ Л.2'),
                                    scoped_context())
    with pytest.raises(ValueError, match='invalid parent'):
        validate_engineering_result(
            {'items': [engineering_item('7', 'p1:native_text:0')], 'questions': []},
            engineering_evidence('Изоляторы для опоры №7'), scoped_context())


# --- rowless reuse in the real completion path -----------------------------

def rowless_fixture():
    """Confirmed supports beyond the registered anchor rows stay rowless."""
    doc, metadata, profile, discovery = inputs()
    native = next(p for p in doc['pages'] if p['native_text']['status'] == 'usable')
    prefix = f'p{native["page"]}:native_text:'
    index = len(native['native_text']['blocks'])
    numbered = {}
    for number in ('199', '200', '201', '202', '203', '204'):
        text = (f'Опора №{number} существующая ВЛ-10кВ ф.01 ПС Чулпаново'
                if number != '204' else f'Опора №{number} существующая')
        native['native_text']['blocks'].append({'text': text, 'bbox_pt': [10, 10, 400, 30]})
        numbered[number] = prefix + str(index)
        index += 1
        discovery['items'].append({'entity_type': 'support', 'entity_label': f'№{number}',
                                    'existing': 'existing', 'field_key': 'support.drawing_label',
                                    'raw_value': f'№{number}', 'unit': None,
                                    'evidence_refs': [numbered[number]]})
    from ai36_pdf.discovery import records_for_discovery
    from ai36_pdf.llm_batch import _digest
    discovery['covered_evidence_ids'] = [r['evidence_id'] for r in records_for_discovery(doc)]
    discovery['extracted_sha256'] = _digest(doc)
    return doc, metadata, profile, discovery, numbered


def page_of(ref):
    return int(ref.split(':')[0][1:])


def prepared_rowless():
    from ai36_pdf.completion import prepare_completion
    doc, metadata, profile, discovery, numbered = rowless_fixture()
    facts, bindings, review = prepare_completion(doc, metadata, profile, sheet=SHEET,
                                                 discovery=discovery)
    return doc, profile, facts, bindings, review, numbered


def assert_rowless_confirmed(facts, review):
    supports = [e for e in facts['entities'] if e.get('entity_type') == 'support']
    rowless = {e['entity_id'] for e in supports
               if not any(row['entity_id'] == e['entity_id'] for row in review['rows'])}
    assert any(entity_id.endswith(':local:203') for entity_id in rowless)
    assert not any(entity_id.endswith(':local:204') for entity_id in rowless)
    labels = {f['entity_id'] for f in facts['facts']
              if f['field_key'] == 'support.drawing_label' and f['status'] == 'present'
              and f.get('normalized_value') == '№203'}
    assert labels and labels <= rowless


def test_rowless_confirmed_support_is_reused_not_duplicated():
    doc, profile, facts, bindings, review, numbered = prepared_rowless()
    assert_rowless_confirmed(facts, review)
    item = {'entity_type': 'support', 'entity_label': '№203',
            'field_key': 'support.drawing_label', 'raw_value': '№203',
            'normalized_value': '№203', 'unit': None,
            'evidence_refs': [numbered['203']], 'source_page': page_of(numbered['203']),
            'normalization': 'verbatim', 'rationale': 'Подтверждено исходной строкой.',
            'parent_entity_label': None}
    artifact = semantic_artifact(profile, doc, [item])
    facts, bindings, review = apply_semantic_mapping(doc, facts, bindings, review,
                                                     profile, artifact)
    supports = [e for e in facts['entities'] if e.get('entity_type') == 'support']
    assert not any(':semantic:' in e['entity_id'] and e['entity_id'].endswith(':203')
                   for e in supports)
    assert sum(e['entity_id'].endswith(':203') for e in supports) == 1
    # The proven primary-line scope is the positive proof of belonging: the
    # semantic item was applied to the existing rowless identity.
    reused = [selection for selection in review['semantic_mapping']['selections']
              if selection['field_key'] == 'support.drawing_label']
    assert reused and all(selection['entity_id'].endswith(':local:203')
                          for selection in reused)
    assert not any(entry.get('label') == '№203'
                   for entry in review['semantic_mapping']['support_admissions'])
    assert any(f['entity_id'].endswith(':local:203') and f['field_key'] == 'support.drawing_label'
               for f in facts['facts'])


def test_unscoped_support_is_never_joined_by_a_lone_number():
    doc, profile, facts, bindings, review, numbered = prepared_rowless()
    assert_rowless_confirmed(facts, review)
    # A fresh citation that no confirmed identity is attached to and that names
    # no circuit: a lone local number must not merge it to the rowless entity.
    native = next(p for p in doc['pages'] if p['native_text']['status'] == 'usable')
    index = len(native['native_text']['blocks'])
    native['native_text']['blocks'].append({'text': 'Установка опоры №204 на участке',
                                            'bbox_pt': [10, 70, 400, 90]})
    fresh = f'p{native["page"]}:native_text:{index}'
    item = {'entity_type': 'support', 'entity_label': '№204',
            'field_key': 'support.drawing_label', 'raw_value': '№204',
            'normalized_value': '№204', 'unit': None,
            'evidence_refs': [fresh], 'source_page': native['page'],
            'normalization': 'verbatim', 'rationale': 'Линия в цитате не названа.',
            'parent_entity_label': None}
    artifact = semantic_artifact(profile, doc, [item])
    facts, bindings, review = apply_semantic_mapping(doc, facts, bindings, review,
                                                     profile, artifact)
    ids = {e['entity_id'] for e in facts['entities'] if e.get('entity_type') == 'support'}
    local = f'support:{doc["document"]["sha256"][:12]}:local:204'
    semantic = [e for e in ids if ':semantic:' in e and e.endswith(':204')]
    assert local not in ids and not semantic
    assert not review['semantic_mapping']['selections']
    assert any(row['reason'] == 'support_parent_line_unproven'
               for row in review['semantic_mapping']['rejected_items'])


def test_saved_legacy_parent_resolves_by_registry_regardless_of_row():
    doc, profile, facts, bindings, review, numbered = prepared_rowless()
    assert_rowless_confirmed(facts, review)
    page = page_of(numbered['203'])
    native = next(p for p in doc['pages'] if p['page'] == page)
    index = len(native['native_text']['blocks'])
    native['native_text']['blocks'].append(
        {'text': 'Арматура сцепная для опоры №203 ВЛ-10кВ ф.01 ПС Чулпаново',
         'bbox_pt': [10, 10, 400, 30]})
    ref = f'p{page}:native_text:{index}'
    semantics = {'schema_version': '1.0.0', 'source_document_sha256': doc['document']['sha256'],
                 'provider': 'openrouter', 'model': 'offline-registry-test',
                 'items': [{'mark_raw': None, 'description_raw': 'Арматура сцепная для опоры №203',
                            'unit_raw': None, 'quantity_raw': None,
                            'parent_entity_id': 'support:203', 'scope': 'support',
                            'category': None, 'evidence_refs': [ref]}],
                 'questions': []}
    facts, bindings, review = plan_material_bindings(doc, facts, bindings, review,
                                                     profile, semantics)
    # The rowless entity itself remains unbound: placement is still pending.
    assert not any(row['entity_id'].endswith(':local:203') for row in review['rows'])
    assert any(entry.get('status') == 'category_unresolved'
               for entry in review['material_resolution'])


def test_saved_legacy_parent_without_scope_proof_is_rejected():
    doc, profile, facts, bindings, review, numbered = prepared_rowless()
    assert_rowless_confirmed(facts, review)
    page = page_of(numbered['203'])
    native = next(p for p in doc['pages'] if p['page'] == page)
    index = len(native['native_text']['blocks'])
    native['native_text']['blocks'].append(
        {'text': 'Арматура сцепная для опоры №203', 'bbox_pt': [10, 10, 400, 30]})
    ref = f'p{page}:native_text:{index}'
    semantics = {'schema_version': '1.0.0', 'source_document_sha256': doc['document']['sha256'],
                 'provider': 'openrouter', 'model': 'offline-registry-test',
                 'items': [{'mark_raw': None, 'description_raw': 'Арматура сцепная для опоры №203',
                            'unit_raw': None, 'quantity_raw': None,
                            'parent_entity_id': 'support:203', 'scope': 'support',
                            'category': None, 'evidence_refs': [ref]}],
                 'questions': []}
    _, _, result = plan_material_bindings(doc, facts, bindings, review, profile, semantics)
    assert result['engineering_parent_resolutions'][0]['canonical'] is None


def test_invented_rowless_parent_is_rejected_even_with_a_matching_hash():
    doc, profile, facts, bindings, review, numbered = prepared_rowless()
    page = page_of(numbered['203'])
    native = next(p for p in doc['pages'] if p['page'] == page)
    index = len(native['native_text']['blocks'])
    native['native_text']['blocks'].append(
        {'text': 'Арматура сцепная для опоры №203 ВЛ-10кВ ф.01 ПС Чулпаново',
         'bbox_pt': [10, 10, 400, 30]})
    ref = f'p{page}:native_text:{index}'
    invented = f"support:{doc['document']['sha256'][:12]}:local:999"
    semantics = {'schema_version': '1.0.0', 'source_document_sha256': doc['document']['sha256'],
                 'provider': 'openrouter', 'model': 'offline-registry-test',
                 'items': [{'mark_raw': None, 'description_raw': 'Арматура сцепная для опоры №203',
                            'unit_raw': None, 'quantity_raw': None,
                            'parent_entity_id': invented, 'scope': 'support',
                            'category': None, 'evidence_refs': [ref]}],
                 'questions': []}
    _, _, result = plan_material_bindings(doc, facts, bindings, review, profile, semantics)
    assert result['engineering_parent_resolutions'][0]['canonical'] is None


def test_exact_rowless_parent_id_stays_acceptable():
    doc, profile, facts, bindings, review, numbered = prepared_rowless()
    page = page_of(numbered['203'])
    native = next(p for p in doc['pages'] if p['page'] == page)
    index = len(native['native_text']['blocks'])
    native['native_text']['blocks'].append({'text': 'Арматура сцепная для опоры №203',
                                            'bbox_pt': [10, 10, 400, 30]})
    ref = f'p{page}:native_text:{index}'
    exact = f"support:{doc['document']['sha256'][:12]}:local:203"
    semantics = {'schema_version': '1.0.0', 'source_document_sha256': doc['document']['sha256'],
                 'provider': 'openrouter', 'model': 'offline-registry-test',
                 'items': [{'mark_raw': None, 'description_raw': 'Арматура сцепная для опоры №203',
                            'unit_raw': None, 'quantity_raw': None,
                            'parent_entity_id': exact, 'scope': 'support',
                            'category': None, 'evidence_refs': [ref]}],
                 'questions': []}
    facts, bindings, review = plan_material_bindings(doc, facts, bindings, review,
                                                     profile, semantics)
    assert review['engineering_semantics']['items'][0]['parent_entity_id'] == exact


# --- descent/branch-wire conductor role ------------------------------------

def logical_rows_for(texts, source='native_text'):
    rows = []
    for index, text in enumerate(texts):
        rows.append({'page': 1, 'evidence_source': source, 'status': 'readable',
                     'native_block_indices': [index] if source == 'native_text' else None,
                     'block_indices': None if source == 'native_text' else [index],
                     'mark_raw': 'СИП-2 3х50+1х54,6', 'description_raw': text})
    return rows


def descent_records(texts, source='native_text'):
    return {f'p1:{source}:{index}': {'evidence_id': f'p1:{source}:{index}', 'page': 1,
                                      'source': source, 'block_index': index, 'text': text}
            for index, text in enumerate(texts)}


def review_conductor_scope(proposals, records, rows):
    from ai36_pdf.support_identity import LineWriteGuard
    kept, excluded, _ = review_scope(proposals, records, rows, LineWriteGuard(records, ()))
    return kept, excluded


def test_descent_wire_row_never_proves_the_main_conductor():
    records = descent_records(['Провод спуска СИП-2 3х50+1х54,6 к ЩУ',
                                'Строительство ВЛ 0,4 кВ проводом СИП-2 3х50+1х54,6'])
    rows = logical_rows_for(['Провод спуска СИП-2 3х50+1х54,6 к ЩУ',
                             'Строительство ВЛ 0,4 кВ проводом СИП-2 3х50+1х54,6'])
    item = {'field_key': 'conductor.mark', 'raw_value': 'СИП-2 3х50+1х54,6',
            'evidence_refs': ['p1:native_text:0']}
    authorised, evidence = descent_wire_evidence(item['evidence_refs'], records, rows,
                                                 item['raw_value'])
    assert authorised and evidence[0]['logical_rows']
    kept, excluded = review_conductor_scope([(item, None)], records, rows)
    assert not kept and excluded[0]['reason'] == DESCENT_EXCLUSION_REASON
    main = {**item, 'evidence_refs': ['p1:native_text:1']}
    kept, excluded = review_conductor_scope([(main, None)], records, rows[:1])
    assert kept and not excluded
    # An OCR-owned descent row excludes too; rowless non-proof is also withheld.
    ocr_records = descent_records(['Провод спуска СИП-2 3х50+1х54,6'], 'ocr')
    ocr_rows = logical_rows_for(['Провод спуска СИП-2 3х50+1х54,6'], 'ocr')
    kept, excluded = review_conductor_scope([({**item, 'evidence_refs': ['p1:ocr:0']}, None)],
                                            ocr_records, ocr_rows)
    assert excluded and excluded[0]['reason'] == DESCENT_EXCLUSION_REASON
    kept, excluded = review_conductor_scope([({**item, 'evidence_refs': ['p1:ocr:0']}, None)],
                                            ocr_records, [])
    assert not kept and excluded[0]['reason'] == UNPROVEN_REASON


def test_type_material_table_exclusion_keeps_its_stricter_policy():
    records = descent_records(['Изоляторы ШФ-20 для опор СИП'])
    rows = [{'page': 1, 'evidence_source': 'native_text', 'status': 'readable',
             'item_kind': 'specification_row', 'scope': 'type_reference',
             'native_block_indices': [0], 'block_indices': None,
             'mark_raw': 'СИП-2 3х50+1х54,6', 'description_raw': 'Изоляторы ШФ-20 для опор СИП'}]
    item = {'field_key': 'conductor.mark', 'raw_value': 'СИП-2 3х50+1х54,6',
            'evidence_refs': ['p1:native_text:0']}
    kept, excluded = review_conductor_scope([(item, None)], records, rows)
    assert excluded and excluded[0]['reason'] == EXCLUSION_REASON


# --- support ranges --------------------------------------------------------

def test_range_endpoints_are_spans_not_individual_supports():
    assert range_endpoint_mentions('Установка опор №99–102 на участке') == {'99', '102'}
    # A directly written №99 stays an individual mention; the far endpoint
    # (never written on its own) remains a span endpoint.
    assert range_endpoint_mentions('Опора №99 и №99–102') == {'102'}
    assert range_endpoint_mentions('Опора №99, опора №102 и №99–102') == set()
    assert range_endpoint_mentions('Опора №102') == set()


def test_discovery_rejects_range_endpoint_labels():
    records = [{'evidence_id': 'p1:ocr:0', 'text': 'Установка опор №99–102 на участке'}]
    def item(label, raw):
        return {'entity_type': 'support', 'entity_label': label, 'existing': 'unknown',
                'field_key': 'support.drawing_label', 'raw_value': raw, 'unit': None,
                'evidence_refs': ['p1:ocr:0']}
    result = validate_discovery_response(
        {'items': [item('№99–102', '№99–102'), item('№99', '№99')], 'questions': []}, records)
    reasons = {entry['reason'] for entry in result[1]}
    assert reasons == {'support_range_is_not_an_individual_label',
                       'support_label_is_range_endpoint'}
    direct = [{'evidence_id': 'p1:ocr:0', 'text': 'Опора №99 и №99–102 на участке'}]
    result = validate_discovery_response({'items': [item('№99', '№99')], 'questions': []}, direct)
    assert result[0]['items'] and not result[1]


def test_semantic_mapping_rejects_a_range_endpoint_label():
    doc, _, profile, _ = inputs()
    native = next(p for p in doc['pages'] if p['native_text']['status'] == 'usable')
    native['native_text']['blocks'].append(
        {'text': 'Установка опор №99–102 на участке', 'bbox_pt': [10, 10, 400, 30]})
    index = len(native['native_text']['blocks']) - 1
    from ai36_pdf.discovery import records_for_discovery
    from ai36_pdf.semantic_mapping import field_catalog
    context = {'known_supports': [], 'field_catalog': field_catalog(profile, SHEET),
               'sheet': SHEET}
    item = {'entity_type': 'support', 'entity_label': '№99',
            'field_key': 'support.drawing_label', 'raw_value': '№99',
            'normalized_value': '№99', 'unit': None,
            'evidence_refs': [f'p{native["page"]}:native_text:{index}'],
            'source_page': native['page'], 'normalization': 'verbatim',
            'rationale': 'Метка не подтверждена как отдельная опора.',
            'parent_entity_label': None}
    with pytest.raises(ValueError, match='support_label_is_range_endpoint'):
        validate_semantic_result({'items': [item], 'questions': []},
                                 records_for_discovery(doc), context, profile, SHEET)
