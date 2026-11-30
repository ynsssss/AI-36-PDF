"""A station is not an apparatus of the line ending at that station."""
import json
from pathlib import Path

from openpyxl import load_workbook
import pytest

from ai36_pdf.llm_batch import _digest
from ai36_pdf.mapping import map_structured_facts
from ai36_pdf.semantic_mapping import apply_semantic_mapping, field_catalog, validate_semantic_result
from ai36_pdf.template import export_workbook
from test_delivery_review_equipment import _build, _fact

T = Path(__file__).resolve().parents[1] / 'artifacts/templates'
HV = 'ВЛ-6-10кВ'
TYPE = 'СТП-(ТП)-ВВ-16(10)-10/0,4-УХЛ1-93109'
INSTALL = 'Установка СТП 10/0,4 кВ на 16 кВА №162'
LINE = 'ВЛ 10 кВ ф.7 ПС Озеро'
SWITCH = 'РЛНД-1-10'
REASON = 'substation_is_not_line_equipment'


def proposal(label, raw, ref, field='equipment.name'):
    return dict(entity_type='equipment', entity_label=label, raw_value=raw, normalized_value=raw,
                field_key=field, source_page=1, unit=None, evidence_refs=[ref],
                rationale='Дословное чтение из строки.', normalization='substring')


@pytest.mark.parametrize(('label', 'literal', 'raw', 'reject'), [
    ('СТП-162', INSTALL, INSTALL, True),
    ('Аппарат', TYPE, TYPE, True),
    ('Комплект', '2. Монтаж КТП 6/0,4 кВ №77', 'КТП', True),
    ('Автомат', 'В составе СТП №77: автомат ВА57-35', 'ВА57-35', True),
    ('СТП №77', 'Монтаж проектируемой СТП №77. Мнемокод 91802', '91802', True),
    ('Разъединитель', 'Установка СТП №77. На линии до СТП №77 установить РЛНД-1-10', SWITCH, False),
    ('Разъединитель', '1. Установка СТП №77\n2. Монтаж РЛНД-1-10 на линии', SWITCH, False),
    ('Автомат', '1. Монтаж РЛНД на линии\n2. Комплектация СТП №77: автомат ВА57-35', 'ВА57-35', True),
    ('Разъединитель', 'РЛНД-1-10 на линии от СТП №77', SWITCH, False),
])
def test_explicit_station_role(label, literal, raw, reject):
    profile = json.loads((T/'canonical_template_profile.v11.json').read_bytes())
    ref = 'p1:native_text:0'
    evidence = [dict(page=1, evidence_id=ref, text=literal)]
    ctx = dict(known_supports=[], field_catalog=field_catalog(profile, HV))
    payload = dict(items=[proposal(label, raw, ref)], questions=[])
    if reject:
        with pytest.raises(ValueError, match=REASON):
            validate_semantic_result(payload, evidence, ctx, profile, HV)
    else:
        assert validate_semantic_result(payload, evidence, ctx, profile, HV)['items'][0]['raw_value'] == raw


@pytest.mark.parametrize('reverse', [False, True])
def test_station_does_not_consume_an_apparatus_slot(tmp_path, reverse):
    # Deliberately constructed offline proposals, not a project-model run.
    doc, facts, bindings, review, _, artifact = _build([], supports=(), support_rows=())
    profile = json.loads((T/'canonical_template_profile.v11.json').read_bytes())
    review['sheet'] = HV
    facts['facts'] = [_fact('line.name', 'line:1', LINE)]
    literals = [LINE, INSTALL, TYPE, 'В составе СТП №77: автомат ВА57-35',
                f'Монтаж {SWITCH} на {LINE} до СТП №77']
    doc['pages'][0]['native_text']['blocks'] = [dict(text=s, bbox_pt=[10, 20*i, 420, 20*i+10])
                                                for i, s in enumerate(literals)]
    fields = [('СТП-162', INSTALL), ('Аппарат', TYPE), ('Автомат', 'ВА57-35'), ('Разъединитель', SWITCH)]
    items = [proposal(label, text, f'p1:native_text:{i}') for i, (label, text) in enumerate(fields, 1)]
    artifact.update(items=items[::-1] if reverse else items, sheet=HV, extracted_sha256=_digest(doc),
                    profile_sha256=_digest(profile), profile_id=profile['profile_id'])
    updated, plan, result = apply_semantic_mapping(doc, facts, bindings, review, profile, artifact)
    sem = result['semantic_mapping']
    assert sem['equipment_rows'] == {'Разъединитель': 6}
    assert sorted((r['item']['raw_value'], r['reason']) for r in sem['rejected_items']) == sorted(
        (text, REASON) for _, text in fields[:-1])
    writes = map_structured_facts(updated, profile, bindings=plan['bindings'], row_entities=plan['row_entities'])['writes']
    out = tmp_path/'control.xlsx'
    export_workbook(T/'canonical_blank.v11.xlsx', out, profile, writes=writes)
    wb = load_workbook(out, read_only=True)
    try:
        assert wb[HV]['O6'].value == SWITCH
        assert all(wb[HV][f'{col}12'].value is None for col in 'NOPQ')
    finally:
        wb.close()


def test_saved_response_quarantines_station_without_losing_line_switch(tmp_path):
    from ai36_pdf.cli import main
    from ai36_pdf.discovery import VERSION, records_for_discovery
    from ai36_pdf.pdf_extract import PDFExtractConfig, extract_pdf
    from test_project_run_acceptance import _write_pdf

    path = _write_pdf(tmp_path/'role.pdf', [LINE, INSTALL, f'На {LINE} установить {SWITCH} до СТП №77'])
    doc = extract_pdf(path, config=PDFExtractConfig(render_native=False))
    records = records_for_discovery(doc)
    def ref_for(text):
        hit, = [r['evidence_id'] for r in records if r['text'].strip() == text]
        return hit
    rr = ref_for(LINE)
    discovery = dict(schema_version='1.0.0', endpoint=None, rejected_items=[], request_hashes=['b'*64],
        covered_evidence_ids=[r['evidence_id'] for r in records], source_document_sha256=doc['document']['sha256'],
        extracted_sha256=_digest(doc), prompt_version=VERSION, provider='offline-test', model='offline-test',
        items=[dict(entity_type='line', entity_label=None, existing='unknown', field_key='line.name',
                    raw_value=LINE, unit=None, evidence_refs=[rr])], questions=[])
    bad = proposal('Аппарат', INSTALL, ref_for(INSTALL))
    good = proposal('Разъединитель', SWITCH, ref_for(f'На {LINE} установить {SWITCH} до СТП №77'))
    for name, data in [('doc', doc), ('discovery', discovery), ('response', dict(items=[bad, good], questions=[]))]:
        (tmp_path/f'{name}.json').write_text(json.dumps(data, ensure_ascii=False), encoding='utf8')
    sem = tmp_path/'semantic.json'
    common = [str(tmp_path/'doc.json'), '--profile', str(T/'canonical_template_profile.v11.json'),
              '--discovery', str(tmp_path/'discovery.json'), '--sheet', HV]
    assert main(['semantic-map', *common, '--response', str(tmp_path/'response.json'), '--offline', '--output', str(sem)]) == 0
    artifact = json.loads(sem.read_bytes())
    assert [i['raw_value'] for i in artifact['items']] == [SWITCH]
    rejection, = artifact['rejected_items']
    assert rejection['reason'] == REASON and rejection['proposal'] == bad
    out = tmp_path/'written.xlsx'
    assert main(['complete', *common, '--pdf-only', '--no-review-workbook', '--template', str(T/'canonical_blank.v11.xlsx'),
                 '--semantic-mapping', str(sem), '--output', str(out)]) == 0
    wb = load_workbook(out, read_only=True)
    try:
        assert wb[HV]['O6'].value == SWITCH and wb[HV]['O12'].value is None
    finally:
        wb.close()
