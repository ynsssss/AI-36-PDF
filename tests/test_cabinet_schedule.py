import copy
import json
from pathlib import Path

import pytest

from ai36_pdf.llm_batch import _digest
from ai36_pdf.mapping import map_structured_facts
from ai36_pdf.semantic_mapping import PROMPT_VERSION, apply_semantic_mapping

MARK = 'НКУ-ЩУ-9-8'
SPEC = MARK + ' 470х300х180 мм IP54 УХЛ1 (i-PROM.3 2ВА40А)'
SHEET = 'ВЛ-0,4кВ'
SHA = 'a' * 64


def fixture():
    def page(number, cells):
        return {'page': number, 'render': {'dpi': 72}, 'classification': [],
                'native_text': {'status': 'usable', 'blocks': [
                    {'text': text, 'bbox_pt': box} for text, box in cells]},
                'ocr': {'status': 'not_run', 'blocks': []}}

    clause = 'Монтаж ВЩУ со средством коммерческого учета (' + SPEC + ') том №17'
    doc = {'document': {'sha256': SHA}, 'pages': [
        page(1, [('Опора №23 относится к линии.\n§\n' + clause, [20, 50, 500, 135])]),
        page(2, [('2. ' + clause, [20, 50, 500, 135])]),
        page(3, [('Том №17', [400, 80, 480, 100]),
                 ('ИСУЭ-СК.ТР-Т17-2025', [370, 50, 510, 70]),
                 ('Установка ' + SPEC, [160, 130, 550, 150])]),
        page(4, [('Таблица 1 - Спецификация', [975, 27, 1156, 43]),
                 ('Поз\nОбозначение\nНаименование\nЕд.\nизм.', [617, 61, 996, 88]),
                 ('Кол-', [1011, 61, 1037, 74]), ('во', [1017, 75, 1030, 88]),
                 ('Масса', [1058, 61, 1091, 74]), ('ед.кг\nПримечание', [1060, 67, 1172, 88]),
                 (SPEC.replace(' ', '\n', 1).rsplit(' ', 1)[0], [644, 94, 742, 129]),
                 ('2ВА40А)', [673, 131, 712, 141]),
                 ('  Щит учета;\nшт\n1\n-\n84999', [747, 111, 1153, 123]),
                 ('1\nСИП-4 4x16\nПровод;\nм\n7\n11742*', [623, 145, 1154, 157]),
                 (SPEC, [403, 672, 573, 700]),
                 ('ИСУЭ-СК.ТР-Т17-2025', [956, 716, 1054, 728]),
                 ('Установка ' + SPEC + ' на опоре ВЛИ 0,4 кВ', [835, 746, 1034, 770]),
                 ('Схема установки', [894, 800, 974, 812])]),
    ]}
    def item(page_number, index, field, raw, value=None, parent=None):
        return dict(entity_type='equipment', entity_label='ВЩУ', field_key='equipment.' + field,
                    raw_value=raw, normalized_value=raw if value is None else value, unit=None,
                    evidence_refs=[f'p{page_number}:native_text:{index}'], source_page=page_number,
                    normalization='numeric' if field == 'quantity' else 'verbatim',
                    parent_entity_label=parent, rationale='Исходное предложение')
    items = [item(1, 0, 'mark', MARK), item(2, 0, 'mark', MARK), item(4, 10, 'mark', MARK),
             item(4, 10, 'name', SPEC), item(4, 8, 'quantity', '1', 1)]
    return doc, items, item


def run(doc, items, supports=()):
    profile = json.loads((Path(__file__).resolve().parents[1] /
                          'artifacts/templates/canonical_template_profile.v10.json').read_text())
    entities = [dict(entity_id=key, entity_type=kind, document_sha256=SHA, parent_entity_id=None,
                     status='provisional', identifiers=[], source_labels=[], evidence_fact_ids=[])
                for key, kind in [('project:1', 'project'), ('line:1', 'line'),
                                  *((f'support:{n}', 'support') for n in supports)]]
    review = {'sheet': SHEET, 'rows': [{'row': 4, 'entity_id': 'project:1'},
                                      {'row': 6, 'entity_id': 'line:1'},
                                      *[{'row': i, 'entity_id': f'support:{n}',
                                         'description': f'Опора №{n}'} for i, n in enumerate(supports, 5)]],
              'support_parent_proofs': {f'support:{n}': {} for n in supports}}
    # Use non-equipment rows outside the three cabinet slots for support controls.
    for i, row in enumerate(review['rows'][2:], 10):
        row['row'] = i
    artifact = dict(schema_version='1.0.0', source_document_sha256=SHA, extracted_sha256=_digest(doc),
                    profile_sha256=_digest(profile), profile_id=profile['profile_id'], sheet=SHEET,
                    provider='replay', model='saved', prompt_version=PROMPT_VERSION,
                    items=items, questions=[], rejected_items=[])
    original = copy.deepcopy(artifact)
    facts, bindings, review = apply_semantic_mapping(
        doc, {'schema_version': '1.0', 'entities': entities, 'facts': [], 'derivations': [],
              'review_issues': [], 'document': {'sha256': SHA, 'path': 'test.pdf', 'page_count': 4}},
        {'bindings': [], 'row_entities': {SHEET: {}}}, review, profile, artifact)
    assert original == artifact
    writes = map_structured_facts(facts, profile, bindings=bindings['bindings'],
                                  row_entities=bindings['row_entities'])['writes']
    return facts, review['semantic_mapping'], writes


def test_designation_quantity_and_document_owner_share_the_proven_native_row():
    doc, items, _ = fixture()
    facts, review, writes = run(doc, items)
    mark, = [f for f in facts['facts'] if f['field_key'] == 'equipment.mark']
    qty, = [f for f in facts['facts'] if f['field_key'] == 'equipment.quantity']
    assert mark['entity_id'] == qty['entity_id']
    assert qty['normalized_value'] == 1
    assert qty['unit'] == 'шт'
    assert {p['config']['evidence_id'] for p in qty['provenance']} >= {'p4:native_text:6', 'p4:native_text:8'}
    assert {p['config']['evidence_id'] for p in mark['provenance']} >= {'p1:native_text:0', 'p4:native_text:6'}
    assert len([w for w in writes if w['field_key'] in {'equipment.mark', 'equipment.quantity'}]) == 2
    assert len(review['cabinet_schedule_reconciliations'][0]['original_proposals']) == len(items)


def test_project_facts_keep_specification_count_without_a_support_owner():
    from ai36_pdf.project_document_facts import extract_project_facts
    from ai36_pdf.project_routes import evidence_index
    doc, _, _ = fixture()
    def cabinets(index):
        return [f for f in extract_project_facts(doc, [], index) if f['role'].startswith('cabinet.')]
    index = evidence_index(doc)
    facts = cabinets(index)
    assert len(facts) == 2 and {f['owner_id'] for f in facts} == {'local:cabinet:volume:17'}
    assert all(f['sheet'] is None and 'опор' not in f['owner'] for f in facts)
    assert {f['role']:f['value'] for f in facts} == {'cabinet.designation':SPEC, 'cabinet.specification_count':1}
    count = next(f for f in facts if f['role']=='cabinet.specification_count')
    assert count['unit']=='шт' and type(count['value']) is int
    assert set(count['refs']) >= {'p1:native_text:0', 'p3:native_text:0', 'p4:native_text:6', 'p4:native_text:8'}
    assert not cabinets({ref:r for ref,r in index.items() if ref != 'p4:native_text:8'})


@pytest.mark.parametrize('mutation', ['outside_row', 'wrong_header', 'different_volume', 'other_quantity', 'explicit_support'])
def test_reconciliation_requires_geometry_volume_and_no_parent_or_count_conflict(mutation):
    doc, items, _ = fixture()
    blocks = doc['pages'][3]['native_text']['blocks']
    if mutation == 'outside_row':
        blocks[6]['bbox_pt'][1] = 160
        blocks[6]['bbox_pt'][3] = 195
    elif mutation == 'wrong_header':
        blocks[2]['text'] = 'Всего'
    elif mutation == 'different_volume':
        blocks[11]['text'] = 'ИСУЭ-СК.ТР-Т18-2025'
    elif mutation == 'other_quantity':
        items[-1].update(raw_value='84999', normalized_value=84999)
    else:
        doc['pages'][1]['native_text']['blocks'][0]['text'] += ' на опоре №22'
    _, review, writes = run(doc, items)
    assert not review.get('cabinet_schedule_reconciliations') or not any(
        w['field_key'] == 'equipment.quantity' for w in writes)


def test_two_explicit_supports_with_identical_cabinet_model_remain_distinct():
    doc, items, item = fixture()
    for n in ('21', '22'):
        blocks = doc['pages'][1]['native_text']['blocks']
        blocks.append({'text': f'Монтаж {MARK} на опоре №{n}', 'bbox_pt': [20, 200, 400, 215]})
        items.append(item(2, len(blocks) - 1, 'mark', MARK, parent=f'№{n}'))
    facts, _, _ = run(doc, items, ('21', '22'))
    assert {e['parent_entity_id'] for e in facts['entities'] if e['entity_type'] == 'equipment'} >= {
        'support:21', 'support:22'}
