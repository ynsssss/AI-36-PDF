import json
from pathlib import Path

import pytest
from openpyxl import load_workbook

from ai36_pdf.llm_batch import _digest
from ai36_pdf.mapping import map_structured_facts
from ai36_pdf.semantic_mapping import PROMPT_VERSION, apply_semantic_mapping
from ai36_pdf.template import export_workbook

ROOT = Path(__file__).resolve().parents[1]
SHEET = 'ВЛ-0,4кВ'
FEEDER = 'ВЛ 0,4 кВ Л.17 КТП-81246'
OTHER = 'ВЛ 0,4 кВ Л.17 КТП-99011'
MARK = 'СИП-5 4х35'


def fixture(case):
    def page(number, source, cells):
        box = 'bbox_pt' if source == 'native_text' else 'bbox_px'
        return {'page': number, 'render': {'dpi': 72}, 'classification': [],
                source: {'status': 'usable' if source == 'native_text' else 'success',
                         'engine': 'fixture', 'blocks': [{'text': value, box: bbox}
                                                         for value, bbox in cells]}}

    title = 'Строительство ' + FEEDER
    pages = [page(2, 'native_text', [
        ('ЗАДАНИЕ НА ПРОЕКТИРОВАНИЕ', [50, 50, 300, 68]),
        (title, [50, 80, 350, 96]),
    ])]
    lead = ('Строительство ' + OTHER if case == 'foreign_design' else title) + ' отдельным фидером'
    if case == 'descent_design':
        lead += ' для спуска с опоры'
    pages.append(page(11, 'ocr', [
        (lead + ' проводом марки', [50, 99, 750, 120]),
        (MARK + ' протяженностью Lстр.=99м.', [55, 118, 385, 136]),
        *([('2. ' + title + ' проводом марки СИП-4 2х25.', [50, 145, 735, 166])]
          if case == 'competing_mark' else []),
    ]))
    desc = 'Монтаж провода ' + MARK
    if case == 'descent_row':
        desc += ' на спуске'
    pages.append(page(17, 'ocr', [
        ('Кол-во', [641, 56, 686, 76]), ('№', [35, 56, 45, 76]),
        ('Наименование', [270, 55, 361, 76]), ('Ед. изм.', [565, 55, 615, 76]),
        ('Монтажные работы ' + (OTHER if case == 'foreign_row' else 'ВЛИ-0,4кВ'), [140, 89, 490, 106]),
        ('14', [35, 146, 52, 162]), (desc, [80, 143, 470, 163]),
        ('м', [580, 147, 594, 164]), ('28,5', [651, 147, 671, 165]),
        *([('29', [650, 145, 670, 162])] if case == 'duplicate_quantity' else []),
        ('Монтаж заземления', [80, 177, 470, 195]),
        ('м', [580, 179, 594, 197]), ('45', [652, 178, 669, 198]),
    ]))
    return {'document': {'sha256': 'c' * 64, 'path': 'other.pdf', 'page_count': 17}, 'pages': pages}, title


def replay(case):
    doc, title = fixture(case)
    digest = doc['document']['sha256']
    profile = json.loads((ROOT / 'artifacts/templates/canonical_template_profile.v7.json').read_bytes())
    artifact = dict(schema_version='1.0.0', source_document_sha256=digest, extracted_sha256=_digest(doc),
                    profile_sha256=_digest(profile), profile_id=profile['profile_id'], sheet=SHEET,
                    provider='replay', model='saved', prompt_version=PROMPT_VERSION, questions=[],
                    items=[dict(entity_type='line', entity_label=None, field_key='line.name',
                                raw_value=title, normalized_value=title, unit=None,
                                evidence_refs=['p2:native_text:1'], source_page=2, normalization='verbatim',
                                parent_entity_label=None, rationale='Заголовок задания')])
    project = dict(entity_id='project:1', entity_type='project', document_sha256=digest,
                   parent_entity_id=None, status='provisional', identifiers=[], source_labels=[], evidence_fact_ids=[])
    facts, bindings, review = apply_semantic_mapping(
        doc, dict(schema_version='1.0', entities=[project], facts=[], derivations=[], review_issues=[],
                  document=doc['document']), {'bindings': [], 'row_entities': {SHEET: {'4': 'project:1', '6': 'line:1'}}},
        {'sheet': SHEET, 'rows': [{'row': 4, 'entity_id': 'project:1'}, {'row': 6, 'entity_id': 'line:1'}]},
        profile, artifact)
    mapped = map_structured_facts(facts, profile, bindings=bindings['bindings'], row_entities=bindings['row_entities'])
    assert any(w['field_key'] == 'line.name' for w in mapped['writes'])
    return profile, facts, {w['field_key']: w for w in mapped['writes']}, review


def test_wire_on_changed_feeder_mark_quantity_and_pages(tmp_path):
    profile, facts, writes, _ = replay('positive')
    output = tmp_path / 'wire.xlsx'
    result = export_workbook(ROOT / 'artifacts/templates/canonical_blank.v7.xlsx', output, profile,
                             writes=list(writes.values()))
    assert result['validation_report']['template_integrity'] == 'passed'
    workbook = load_workbook(output)
    try:
        for key, expected in [('conductor.mark', (MARK, 's')), ('length.wire_km', (0.0285, 'n'))]:
            cell = workbook[SHEET][writes[key]['cell']]
            assert (cell.value, cell.data_type) == expected
    finally:
        workbook.close()
    length, = [f for f in facts['facts'] if f['field_key'] == 'length.wire_km']
    assert {r['config']['source_text'] for r in length['provenance'] if r['page'] == 17} >= {
        '28,5', 'м', 'Монтаж провода ' + MARK, 'Монтажные работы ВЛИ-0,4кВ'}
    assert all(r['config']['source_text'] != '45' for r in length['provenance'])


@pytest.mark.parametrize('case', ['descent_row', 'foreign_row', 'duplicate_quantity'])
def test_length_refusal_does_not_remove_mark(case):
    _, _, writes, _ = replay(case)
    assert writes['conductor.mark']['value'] == MARK
    assert 'length.wire_km' not in writes


@pytest.mark.parametrize('case', ['descent_design', 'foreign_design', 'competing_mark'])
def test_without_unique_main_construction_mark_neither_field_is_guessed(case):
    _, _, writes, _ = replay(case)
    assert not {'conductor.mark', 'length.wire_km'} & writes.keys()
