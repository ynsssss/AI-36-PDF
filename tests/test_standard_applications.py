"""Source-bound standard-application validation: accepted proof and rejection gates."""
import copy
import hashlib
import json
import os
from pathlib import Path

import pytest
from PIL import Image

from ai36_pdf.logical_engineering_rows import reconstruct_engineering_rows
from ai36_pdf.standard_applications import validate_standard_applications

ROOT = Path(__file__).resolve().parents[1]
PAGE48_FIXTURE = ROOT / 'tests/fixtures/native_specification_7161756_p48.json'

PROJECT_TEXT = (
    'Монтаж ВЩУ 0,4 кВ (НКУ-ЩУ-3-5 470*300*180 мм IP54 УХЛ1 '
    '(i-PROM.3 2 ВА80А)) том №55.\n'
    'Опоры для ВЛ 0,4 кВ предусмотреть марки СВ-95-3.'
)
COUNT_BLOCKS = ['|Monmax HKS-WUY-3-5 470x500x180 мм 1254 YX/1 ¢ i-PROM.3',
                '0', '4', 'wm', 'LBABCA) mom №55.']
PARENT_BLOCKS = ['Монтаж ВЩУ 0,38KB', 'YA23', '№1']
COUNT_BOXES = [[20, 20, 600, 50], [610, 20, 630, 50], [640, 20, 660, 50],
               [670, 20, 700, 50], [710, 20, 900, 50]]
PARENT_BOXES = [[20, 120, 300, 150], [310, 120, 380, 150], [390, 120, 440, 150]]


def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _crop(render, box, path):
    with Image.open(render) as image:
        image.crop(tuple(box)).save(path)
    return path


def build_fixture(tmp_path):
    """Assemble an extraction from the saved native page 48 and synthetic renders."""
    source = tmp_path / 'source.pdf'
    source.write_bytes(b'standard-application synthetic source identity')
    digest = _sha(source)
    page48 = copy.deepcopy(json.loads(PAGE48_FIXTURE.read_text())['page'])

    count_render = tmp_path / 'p37.png'
    Image.new('RGB', (1200, 400), 'white').save(count_render)
    count_crop_box = [0, 0, 1000, 100]
    count_crop = _crop(count_render, count_crop_box, tmp_path / 'p37_crop.png')
    parent_render = tmp_path / 'p40.png'
    Image.new('RGB', (1200, 400), 'white').save(parent_render)
    parent_crop_box = [0, 100, 600, 200]
    parent_crop = _crop(parent_render, parent_crop_box, tmp_path / 'p40_crop.png')

    project_page = {'page': 4, 'render': {'dpi': 200},
                    'native_text': {'status': 'usable', 'text': PROJECT_TEXT,
                                    'blocks': [{'text': PROJECT_TEXT, 'bbox_pt': [40, 40, 560, 200]}]},
                    'ocr': {'status': 'not_needed', 'blocks': []}}
    count_page = {'page': 37, 'render': {'dpi': 200, 'path': str(count_render)},
                  'native_text': {'status': 'suspect', 'blocks': []},
                  'ocr': {'status': 'success', 'engine': 'fixture',
                          'blocks': [{'text': text, 'bbox_px': box}
                                     for text, box in zip(COUNT_BLOCKS, COUNT_BOXES)]}}
    parent_page = {'page': 40, 'render': {'dpi': 200, 'path': str(parent_render)},
                   'native_text': {'status': 'empty', 'blocks': []},
                   'ocr': {'status': 'success', 'engine': 'fixture',
                           'blocks': [{'text': text, 'bbox_px': box}
                                      for text, box in zip(PARENT_BLOCKS, PARENT_BOXES)]}}
    extracted = {'schema_version': '1.0',
                 'document': {'path': str(source), 'sha256': digest, 'page_count': 48},
                 'pages': [project_page, count_page, parent_page, page48],
                 'fact_groups': [], 'review_issues': []}

    record = {
        'application_id': 'fixture_cabinet_standard_application.v1',
        'document_sha256': digest,
        'parent_reference': 'support:plan:1',
        'project_source': {'page': 4, 'evidence_source': 'native_text',
                           'native_block_indices': [0], 'raw_text': PROJECT_TEXT,
                           'source_blocks': [{'index': 0, 'text': PROJECT_TEXT}]},
        'standard_source': {'page': 48, 'evidence_source': 'native_text',
                            'native_block_indices': [51, 52, 54, 55, 56],
                            'raw_text': ' '.join(page48['native_text']['blocks'][index]['text']
                                                 for index in (51, 52, 54, 55, 56)),
                            'source_blocks': [{'index': index,
                                               'text': page48['native_text']['blocks'][index]['text']}
                                              for index in (51, 52, 54, 55, 56)]},
        'standard_page': 48,
        'installation_count': {
            'document_sha256': digest, 'page': 37, 'dpi': 200,
            'render_sha256': _sha(count_render),
            'render_reproduced_from_source_pdf': True,
            'crop_path': str(count_crop), 'crop_bbox_px': count_crop_box,
            'crop_sha256': _sha(count_crop), 'method': 'visual_transcription',
            'verification': 'visual_review', 'literal_quantity': '1', 'literal_unit': 'шт',
            'raw_ocr_quantity': '4', 'evidence_source': 'ocr',
            'block_indices': [0, 1, 2, 3, 4],
            'raw_text': ' '.join(COUNT_BLOCKS),
            'source_blocks': [{'index': index, 'text': text}
                              for index, text in enumerate(COUNT_BLOCKS)],
            'reviewer': 'fixture reviewer', 'quantity': 1, 'unit': 'шт',
            'literal_text': 'Монтаж НКУ-ЩУ-3-5 470х300х180 мм IP54 УХЛ1 (i-PROM.3 2ВА80А) том №55.',
            'purpose': 'project_cabinet_installation_count',
            'evidence': [{'text': text, 'bbox_px': box}
                         for text, box in zip(COUNT_BLOCKS, COUNT_BOXES)]},
        'parent_association': {
            'document_sha256': digest, 'page': 40, 'dpi': 200,
            'render_sha256': _sha(parent_render),
            'render_reproduced_from_source_pdf': True,
            'crop_path': str(parent_crop), 'crop_bbox_px': parent_crop_box,
            'crop_sha256': _sha(parent_crop), 'method': 'visual_transcription',
            'verification': 'visual_review', 'literal_labels': ['Монтаж ВЩУ 0,38кВ', 'УА23', '№1'],
            'evidence_source': 'ocr', 'block_indices': [0, 1, 2],
            'raw_text': ' '.join(PARENT_BLOCKS),
            'source_blocks': [{'index': index, 'text': text}
                              for index, text in enumerate(PARENT_BLOCKS)],
            'reviewer': 'fixture reviewer', 'association_type': 'shared_leader_endpoint',
            'object_role': 'cabinet_installation', 'parent_reference': 'support:plan:1',
            'evidence': [{'text': text, 'bbox_px': box}
                         for text, box in zip(PARENT_BLOCKS, PARENT_BOXES)]},
    }
    row_entities = {'ВЛ-0,4кВ': {'5': 'support:' + digest[:12] + ':local:1',
                                 '6': 'support:' + digest[:12] + ':local:44'}}
    rows = reconstruct_engineering_rows(extracted)['rows']
    return extracted, rows, row_entities, record


def _validate(extracted, rows, row_entities, applications):
    return validate_standard_applications(extracted, rows, row_entities,
                                          {'applications': applications}, sheet='ВЛ-0,4кВ')


def test_positive_bound_record_builds_relations_without_multiplying_count(tmp_path):
    extracted, rows, row_entities, record = build_fixture(tmp_path)
    result = _validate(extracted, rows, row_entities, [record])
    assert result['accepted'] == 1 and not result['rejected']
    assert len(result['relations']) == 7
    found = {(relation['mark'], relation['quantity'], relation['unit']) for relation in result['relations']}
    assert ('СИП-4 4x16', 7.0, 'м') in found
    assert ('NC 20.1', 0.08, 'упак') in found
    assert ('IEK CTG20-25-K02-050-1', 1.5, 'м') in found
    assert ('НША 16-14 16 мм2', 4.0, 'шт') in found
    for relation in result['relations']:
        assert relation['entity_id'] == 'support:' + extracted['document']['sha256'][:12] + ':local:1'
        assert relation['relation_type'] == 'verified_standard_application_join'
        assert len(relation['evidence']) == 5
        # One installed cabinet never multiplies the table quantities.
        assert relation['quantity'] in (0.03, 0.08, 1.5, 4.0, 7.0)
    audit = result['applications'][0]
    assert audit['status'] == 'accepted'
    assert audit['cabinet_identity'] == ['3', '5', '470', '300', '180', '80', '54']
    assert audit['volume_number'] == 55 and audit['support_number'] == 95
    assert audit['installation_count']['raw_ocr_quantity'] == '4'
    assert audit['installation_count']['read_quantity'] == 1
    rejected_rows = {row['mark']: row['reason_code'] for row in audit['standard_rows']['rejected']}
    assert rejected_rows == {'F207': 'row_status_ambiguous'}
    assert not any(relation['mark'] == 'F207' for relation in result['relations'])
    # Never create a parent row or entity.
    assert set(row_entities['ВЛ-0,4кВ']) == {'5', '6'}


def test_missing_parent_row_entity_is_rejected_not_created(tmp_path):
    extracted, rows, row_entities, record = build_fixture(tmp_path)
    changed = copy.deepcopy(record)
    changed['parent_reference'] = 'support:plan:2'
    changed['parent_association']['parent_reference'] = 'support:plan:2'
    changed['parent_association']['raw_text'] = 'Монтаж ВЩУ 0,38KB YA23 №2'
    changed['parent_association']['source_blocks'][-1]['text'] = '№2'
    changed['parent_association']['evidence'][-1]['text'] = '№2'
    result = _validate(extracted, rows, row_entities, [changed])
    assert result['accepted'] == 0 and result['rejected'] == 1
    codes = {item['code'] for item in result['applications'][0]['reason_codes']}
    assert 'parent_row_entity_missing' in codes
    assert result['relations'] == []
    assert '7' not in row_entities['ВЛ-0,4кВ']


def test_changed_cabinet_rating_variant_is_rejected(tmp_path):
    extracted, rows, row_entities, record = build_fixture(tmp_path)
    page48 = next(page for page in extracted['pages'] if page['page'] == 48)
    page48['native_text']['blocks'][54]['text'] = '  Установка НКУ-ЩУ-3-5 470х300х180\nмм IP54 УХЛ1 (i-PROM.3 2ВА25А) на опоре\n'
    changed = copy.deepcopy(record)
    changed['standard_source']['raw_text'] = ' '.join(
        page48['native_text']['blocks'][index]['text'] for index in (51, 52, 54, 55, 56))
    changed['standard_source']['source_blocks'] = [
        {'index': index, 'text': page48['native_text']['blocks'][index]['text']}
        for index in (51, 52, 54, 55, 56)]
    result = _validate(extracted, rows, row_entities, [changed])
    assert result['accepted'] == 0
    codes = [item['code'] for item in result['applications'][0]['reason_codes']]
    assert any('cabinet_identity' in code for code in codes)


def test_wrong_release_volume_is_rejected(tmp_path):
    extracted, rows, row_entities, record = build_fixture(tmp_path)
    page48 = next(page for page in extracted['pages'] if page['page'] == 48)
    page48['native_text']['blocks'][56]['text'] = 'ИСУЭ-СК.ТР-Т56-2025\n'
    changed = copy.deepcopy(record)
    changed['standard_source']['raw_text'] = ' '.join(
        page48['native_text']['blocks'][index]['text'] for index in (51, 52, 54, 55, 56))
    changed['standard_source']['source_blocks'] = [
        {'index': index, 'text': page48['native_text']['blocks'][index]['text']}
        for index in (51, 52, 54, 55, 56)]
    result = _validate(extracted, rows, row_entities, [changed])
    assert result['accepted'] == 0
    codes = {item['code'] for item in result['applications'][0]['reason_codes']}
    assert 'volume_number_mismatch' in codes


def test_competing_application_parents_reject_both(tmp_path):
    extracted, rows, row_entities, record = build_fixture(tmp_path)
    competitor = copy.deepcopy(record)
    competitor['application_id'] = 'fixture_cabinet_standard_application.competing'
    competitor['parent_reference'] = 'support:plan:2'
    competitor['parent_association']['parent_reference'] = 'support:plan:2'
    result = _validate(extracted, rows, row_entities, [record, competitor])
    assert result['accepted'] == 0 and result['rejected'] == 2
    for audit in result['applications']:
        assert 'competing_application_parent' in {item['code'] for item in audit['reason_codes']}
    assert result['relations'] == []


def test_changed_crop_pixels_are_rejected(tmp_path):
    extracted, rows, row_entities, record = build_fixture(tmp_path)
    crop = Path(record['installation_count']['crop_path'])
    with Image.open(crop) as image:
        doctored = image.convert('RGB')
        doctored.putpixel((5, 5), (0, 0, 0))
        doctored.save(crop)
    result = _validate(extracted, rows, row_entities, [record])
    assert result['accepted'] == 0
    codes = {item['code'] for item in result['applications'][0]['reason_codes']}
    assert 'installation_count_crop_unverified' in codes


def test_conditional_antenna_row_is_never_accepted(tmp_path, monkeypatch):
    extracted, rows, row_entities, record = build_fixture(tmp_path)
    antenna = copy.deepcopy(next(row for row in rows if row['page'] == 48 and row.get('mark_raw')))
    antenna.update(mark_raw='Антенна АН-1', description_raw='Антенна усиленная; при неуверенном сигнале')
    monkeypatch.setattr('ai36_pdf.logical_engineering_rows.reconstruct_engineering_rows',
                        lambda *args, **kwargs: {'rows': [*rows, antenna], 'issues': []})
    result = _validate(extracted, [*rows, antenna], row_entities, [record])
    rejected = {row['mark']: row['reason_code']
                for row in result['applications'][0]['standard_rows']['rejected']}
    assert rejected['Антенна АН-1'] == 'conditional_antenna_row'
    assert not any(relation['mark'] == 'Антенна АН-1' for relation in result['relations'])


def test_identical_repeated_application_is_deduplicated(tmp_path):
    extracted, rows, row_entities, record = build_fixture(tmp_path)
    duplicate = copy.deepcopy(record)
    duplicate['application_id'] = 'fixture_cabinet_standard_application.duplicate'
    result = _validate(extracted, rows, row_entities, [record, duplicate])
    assert result['accepted'] == 1 and result['deduplicated'] == 1
    assert len(result['relations']) == 7
    assert result['applications'][1]['status'] == 'deduplicated'


def _page(extracted, number):
    return next(page for page in extracted['pages'] if page['page'] == number)


def _rebind_native(record, key, page):
    source = record[key]
    indices = source['native_block_indices']
    blocks = page['native_text']['blocks']
    source['raw_text'] = ' '.join(str(blocks[index]['text']) for index in indices)
    source['source_blocks'] = [{'index': index, 'text': str(blocks[index]['text'])}
                               for index in indices]


def test_two_project_volumes_with_first_matching_are_rejected(tmp_path):
    extracted, rows, row_entities, record = build_fixture(tmp_path)
    page = _page(extracted, 4)
    blocks = page['native_text']['blocks']
    blocks[0]['text'] = PROJECT_TEXT + '\nТом №56.'
    changed = copy.deepcopy(record)
    _rebind_native(changed, 'project_source', page)
    result = _validate(extracted, rows, row_entities, [changed])
    assert result['accepted'] == 0 and result['rejected'] == 1
    codes = {item['code'] for item in result['applications'][0]['reason_codes']}
    assert 'project_volume_reference_ambiguous' in codes
    assert result['relations'] == []


def test_two_project_support_families_with_first_matching_are_rejected(tmp_path):
    extracted, rows, row_entities, record = build_fixture(tmp_path)
    page = _page(extracted, 4)
    blocks = page['native_text']['blocks']
    blocks[0]['text'] = PROJECT_TEXT + '\nВторой вариант: марки СВ-110-3.'
    changed = copy.deepcopy(record)
    _rebind_native(changed, 'project_source', page)
    result = _validate(extracted, rows, row_entities, [changed])
    assert result['accepted'] == 0 and result['rejected'] == 1
    codes = {item['code'] for item in result['applications'][0]['reason_codes']}
    assert 'project_support_family_ambiguous' in codes
    assert result['relations'] == []


def test_two_standard_support_families_with_first_matching_are_rejected(tmp_path):
    extracted, rows, row_entities, record = build_fixture(tmp_path)
    page = _page(extracted, 48)
    page['native_text']['blocks'][51]['text'] += ' материалы для стойки СВ 110.'
    changed = copy.deepcopy(record)
    _rebind_native(changed, 'standard_source', page)
    result = _validate(extracted, rows, row_entities, [changed])
    assert result['accepted'] == 0 and result['rejected'] == 1
    codes = {item['code'] for item in result['applications'][0]['reason_codes']}
    assert 'standard_support_family_ambiguous' in codes
    assert result['relations'] == []


def test_conflicting_valid_proofs_for_same_identity_parent_reject_all(tmp_path):
    extracted, rows, row_entities, record = build_fixture(tmp_path)
    competitor = copy.deepcopy(record)
    competitor['application_id'] = 'fixture_cabinet_standard_application.other_proof'
    competitor['installation_count']['reviewer'] = 'second fixture reviewer'
    result = _validate(extracted, rows, row_entities, [record, competitor])
    assert result['accepted'] == 0 and result['rejected'] == 2
    for audit in result['applications']:
        assert 'conflicting_application_proofs' in {
            item['code'] for item in audit['reason_codes']}
    assert result['relations'] == []


def test_parent_record_without_cabinet_callout_is_rejected(tmp_path):
    extracted, rows, row_entities, record = build_fixture(tmp_path)
    page = _page(extracted, 40)
    blocks = page['ocr']['blocks']
    blocks[0]['text'] = 'Монтаж опоры'
    changed = copy.deepcopy(record)
    association = changed['parent_association']
    association['raw_text'] = ' '.join(block['text'] for block in blocks)
    association['source_blocks'] = [{'index': index, 'text': block['text']}
                                    for index, block in enumerate(blocks)]
    association['evidence'] = [{'text': block['text'], 'bbox_px': list(block['bbox_px'])}
                               for block in blocks]
    result = _validate(extracted, rows, row_entities, [changed])
    assert result['accepted'] == 0 and result['rejected'] == 1
    codes = {item['code'] for item in result['applications'][0]['reason_codes']}
    assert 'parent_cabinet_callout_missing' in codes
    assert result['relations'] == []


def test_two_specification_titles_on_standard_page_are_rejected(tmp_path):
    extracted, rows, row_entities, record = build_fixture(tmp_path)
    page = _page(extracted, 48)
    page['native_text']['blocks'].append(
        {'text': 'Таблица 2 - Спецификация\n', 'bbox_pt': [40, 700, 560, 720]})
    result = _validate(extracted, rows, row_entities, [record])
    assert result['accepted'] == 0 and result['rejected'] == 1
    codes = {item['code'] for item in result['applications'][0]['reason_codes']}
    assert 'multiple_specification_titles' in codes
    assert result['relations'] == []


def _real_paths():
    candidates = []
    if os.environ.get('AI36_MAIN_REPO'):
        candidates.append(Path(os.environ['AI36_MAIN_REPO']))
    candidates.extend([ROOT, ROOT.parent, ROOT.parent.parent])
    for candidate in candidates:
        run = candidate / 'artifacts/deliveries/batch5_20261103.v1/runs_tesseract.v1/7161756'
        evidence = candidate / 'artifacts/deliveries/batch5_rework_20261112.evidence.v1/standard_applications.json'
        profile = candidate / 'artifacts/templates/canonical_template_profile.v10.json'
        blank = candidate / 'artifacts/templates/canonical_blank.v10.xlsx'
        metadata = candidate / 'artifacts/deliveries/batch5_20261103.v1/incoming/7161756/project_metadata.json'
        if all(path.exists() for path in (run / 'prepared_document.json',
                                          run / 'object_discovery.json',
                                          evidence, profile, blank, metadata)):
            return {'run': run, 'evidence': evidence, 'profile': profile,
                    'blank': blank, 'metadata': metadata}
    return None


REAL = _real_paths()


def _real_av_binding(bindings, application):
    sheet = 'ВЛ-0,4кВ'
    # The application mentions №95, but the reviewed cabinet leader on p40
    # selects drawing label №1, not the separate existing support №44.
    assert application['support_number'] == 95
    owner = 'support:f2a0736042e0:local:1'
    assert application['parent_entity_id'] == owner
    row, = [row for row, entity in bindings['row_entities'][sheet].items() if entity == owner]
    assert str(application['parent_row']) == row
    av, = [binding for binding in bindings['bindings']
           if binding['sheet'] == sheet and binding['fact_id'] == f'support.other_materials:{owner}']
    assert (av['entity_id'], av['cell']) == (owner, f'AV{row}')
    return av


@pytest.mark.skipif(REAL is None, reason='saved batch5 7161756 artifacts are not available')
def test_real_record_reaches_material_relations_and_av_in_mapper():
    from ai36_pdf.completion import prepare_completion
    from ai36_pdf.mapping import map_structured_facts
    from ai36_pdf.metadata import load_project_metadata
    doc = json.loads((REAL['run'] / 'prepared_document.json').read_text())
    metadata = load_project_metadata(REAL['metadata'], expected_document_sha256=doc['document']['sha256'])
    profile = json.loads(REAL['profile'].read_text())
    discovery = json.loads((REAL['run'] / 'object_discovery.json').read_text())
    payload = json.loads(REAL['evidence'].read_text())
    facts, bindings, review = prepare_completion(
        doc, metadata, profile, sheet='ВЛ-0,4кВ', discovery=discovery,
        standard_applications=payload)
    standard = review['standard_applications']
    assert standard['accepted'] == 1
    relations = [relation for relation in review['material_relations']
                 if relation['relation_type'] == 'verified_standard_application_join']
    assert len(relations) == 7
    assert {relation['mark'] for relation in relations} == {
        'СИП-4 4x16', 'NC 20.1', 'BIC-15.50', 'E 778',
        'Р 645 16-150/4-54,6 мм2 СКАТ', 'IEK CTG20-25-K02-050-1', 'НША 16-14 16 мм2'}
    assert 'F207' not in {relation['mark'] for relation in relations}
    av = _real_av_binding(bindings, standard['applications'][0])
    assert {relation['entity_id'] for relation in relations} == {av['entity_id']}
    mapped = map_structured_facts(facts, profile, bindings=bindings['bindings'],
                                  row_entities=bindings['row_entities'])
    write, = [write for write in mapped['writes'] if write['fact_id'] == av['fact_id']]
    assert (write['sheet'], write['cell'], write['entity_id']) == (av['sheet'], av['cell'], av['entity_id'])
    assert {item['mark_raw'] for item in json.loads(write['value'])['items']} == {
        relation['mark'] for relation in relations}
    assert standard['applications'][0]['installation_count']['raw_ocr_quantity'] == '4'


@pytest.mark.skipif(REAL is None, reason='saved batch5 7161756 artifacts are not available')
def test_real_record_completes_public_cli_with_av_workbook_cell(tmp_path):
    from openpyxl import load_workbook
    from ai36_pdf.cli import main
    output = tmp_path / 'filled.xlsx'
    code = main(['complete', str(REAL['run'] / 'prepared_document.json'),
                 '--metadata', str(REAL['metadata']), '--profile', str(REAL['profile']),
                 '--template', str(REAL['blank']), '--sheet', 'ВЛ-0,4кВ',
                 '--discovery', str(REAL['run'] / 'object_discovery.json'),
                 '--standard-applications', str(REAL['evidence']),
                 '--no-review-workbook', '--output', str(output)])
    assert code == 0
    review = json.loads(output.with_suffix('.review.json').read_text())
    assert review['standard_applications']['accepted'] == 1
    assert review['explicit_standard_applications']['sha256'] == _sha(REAL['evidence'])
    bindings = json.loads(output.with_suffix('.bindings.json').read_text())
    av = _real_av_binding(bindings, review['standard_applications']['applications'][0])
    trace = json.loads(output.with_suffix('.mapping_trace.json').read_text())['entries']
    entry, = [entry for entry in trace if entry['fact_id'] == av['fact_id']]
    assert (entry['cell'], entry['entity_id'], entry['row_entity_id']) == (
        av['cell'], av['entity_id'], av['entity_id'])
    workbook = load_workbook(output, read_only=True)
    try:
        sheet = workbook[av['sheet']]
        assert sheet[f"O{entry['row']}"].value == '№1'
        value = sheet[av['cell']].value
        assert value == entry['value']
        assert all('типовой спецификации' in item['quantity_basis'] for item in json.loads(value)['items'])
        wire, = [item for item in json.loads(value)['items'] if item['mark_raw'] == 'СИП-4 4x16']
        assert (wire['quantity'], wire['unit']) == (7, 'м')
    finally:
        workbook.close()
