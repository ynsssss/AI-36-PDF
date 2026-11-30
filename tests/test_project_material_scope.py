import copy
import json
from typing import Any

import pytest

from ai36_pdf import project_book as pb


@pytest.fixture
def scope_case():
    mark = 'Монтажная скоба'
    raw = '1\nМонтажная скоба\nупак\n0,08'
    parent = 'support:fixture:1'
    cabinet = 'equipment:fixture:2'
    sheet = 'ВЛ-0,4кВ'
    items = [dict(mark_raw=mark, quantity=0.08, unit='упак', raw_labels=[raw],
                  source_pages=[8], quantity_basis='Норма'),
             dict(mark_raw='Стойка', quantity=2, unit='шт')]
    digest = 'source'

    def entry(field, entity, value, cell, row) -> dict[str, Any]:
        return dict(fact_id=field+':'+entity, sheet=sheet, cell=cell, row=row,
                    field_key=field, value=value, entity_id=entity,
                    row_role='support' if entity.startswith('support:') else 'equipment')

    index = {}

    def evidence(page, method, i, text, **extra) -> tuple[str, dict[str, Any]]:
        ref = f'p{page}:{method}:{i}'
        index[ref] = dict(page=page, method=method, text=text)
        block = (dict(native_block_index=i, raw_text=text) if method == 'native_text'
                 else dict(index=i, text=text))
        return ref, dict(page=page, evidence_source=method, source_blocks=[block], **extra)

    spec, row = evidence(8, 'native_text', 1, raw, mark_raw=mark, raw_text=raw)
    title, standard = evidence(8, 'native_text', 2, 'Установка ЩУ-х на опоре')
    standard['source_blocks'] = [dict(index=2, text='Установка ЩУ-х на опоре')]
    work, count = evidence(5, 'ocr', 3, 'Монтаж ЩУ-х', purpose='project_cabinet_installation_count',
                           document_sha256=digest, quantity=1, unit='шт', literal_text='Монтаж ЩУ-х')
    plan, association = evidence(6, 'ocr', 4, 'Монтаж ВЩУ', association_type='shared_leader_endpoint',
                                  object_role='cabinet_installation', parent_reference='support:plan:9',
                                  literal_labels=['Монтаж ВЩУ', '№9'], document_sha256=digest)
    label, label_record = evidence(6, 'ocr', 5, '№9')
    association['source_blocks'] += label_record['source_blocks']
    packed = entry('support.other_materials', parent, json.dumps(dict(parent_entity_id=parent, items=items)), 'AV5', 5)
    packed['row_entity_id'] = parent
    packed['provenance'] = [dict(document_sha256=digest, config=dict(
        relation_type='verified_standard_application_join', relation_evidence=[row, standard, count, association]))]
    equipment = entry('equipment.mark', cabinet, 'ЩУ-х', 'P7', 7)
    equipment['provenance'] = [dict(document_sha256=digest, config=dict(evidence_id=title))]
    base = [packed, entry('support.drawing_label', parent, '№9', 'O5', 5), equipment,
            entry('equipment.quantity', cabinet, 1, 'Q7', 7)]
    correction = dict(base_fact_id=packed['fact_id'], parent_entity_id=parent, cabinet_entity_id=cabinet,
                      cabinet_ref=title, installation_ref=work, plan_ref=plan, support_ref=label,
                      items=[dict(mark=mark, refs=[spec])])
    index['p8:native_text:9'] = dict(page=8, method='native_text', text='Другая строка спецификации')
    return base, index, [correction], digest


def scope_rows(base, index, corrections, digest):
    # Exercise the same row builder called by project-book; keep absence of the
    # behavior an assertion failure on the old implementation.
    if not hasattr(pb, 'base_material_rows'):
        return [['Опора №9']]
    return pb.base_material_rows(base, index, corrections, digest)


def test_only_source_matched_item_is_scoped_to_the_installation(scope_case):
    base, index, corrections, digest = scope_case
    before = copy.deepcopy(base)
    rows = scope_rows(*scope_case)
    assert rows[0][0] == 'Один монтаж ВЩУ (ЩУ-х) на опоре №9'
    legacy = scope_rows(base, index, [], digest)
    assert len(rows) == 2 and rows[0][1:] == legacy[0][1:]
    assert rows[1] == legacy[1] and rows[1][0] == 'Опора №9'
    assert base == before


@pytest.mark.parametrize('mutation', ['missing_item', 'duplicate_item', 'wrong_parent', 'wrong_packed_parent',
                                     'wrong_cabinet', 'wrong_plan', 'wrong_source', 'unknown_ref',
                                     'wrong_count', 'repeat_review', 'duplicate_base', 'duplicate_label', 'unproved'])
def test_scope_correction_requires_a_unique_source_bound_match(scope_case, mutation):
    base, index, corrections, _ = scope_case
    correction = corrections[0]
    packed = json.loads(base[0]['value'])
    if mutation == 'missing_item':
        correction['items'][0]['mark'] = 'Нет такой скобы'
    elif mutation == 'duplicate_item':
        packed['items'].append(copy.deepcopy(packed['items'][0]))
    elif mutation == 'wrong_parent':
        correction['parent_entity_id'] = 'support:fixture:2'
    elif mutation == 'wrong_packed_parent':
        packed['parent_entity_id'] = 'support:fixture:2'
    elif mutation == 'wrong_cabinet':
        correction['cabinet_entity_id'] = 'equipment:fixture:3'
    elif mutation == 'wrong_plan':
        correction['plan_ref'] = correction['support_ref']
    elif mutation in ('wrong_source', 'unknown_ref'):
        correction['items'][0]['refs'] = ['p8:native_text:9' if mutation == 'wrong_source' else 'p9:native_text:9']
    elif mutation == 'wrong_count':
        base[3]['value'] = 2
    elif mutation == 'repeat_review':
        corrections.append(copy.deepcopy(correction))
    elif mutation == 'duplicate_base':
        base.append(copy.deepcopy(base[0]))
    elif mutation == 'duplicate_label':
        base.append(copy.deepcopy(base[1]))
    elif mutation == 'unproved':
        base[0]['provenance'] = []
    base[0]['value'] = json.dumps(packed)
    with pytest.raises(ValueError, match='Material scope correction'):
        scope_rows(*scope_case)
