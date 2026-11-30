"""Saved native specification evidence, with no inferred support allocation."""
import copy
import json
from pathlib import Path

import pytest

from ai36_pdf.logical_engineering_rows import reconstruct_engineering_rows


def fixture():
    saved = json.loads((Path(__file__).parent / 'fixtures/native_specification_7161756_p48.json').read_text())
    return {'document': {'sha256': saved['document_sha256']}, 'pages': [saved['page']]}


def test_composite_specification_preserves_packaging_and_offsets():
    source = fixture()
    original = copy.deepcopy(source)
    rows = reconstruct_engineering_rows(source)['rows']
    row = next((r for r in rows if r.get('mark_raw') == 'NC 20.1'), None)
    assert row is not None
    assert row['description_raw'] == 'Скрепа для ленты 22х20х14 мм 100 штук СКАТ'
    assert row['unit_raw'] == 'упак'
    assert row['quantity_raw'] == '0,08'
    assert row['native_block_indices'] == [7]
    assert row['parent_reference'] is None
    assert row['scope'] == 'support_type'
    for role, offsets in row['composite_proof']['source_text_offsets'].items():
        assert ' '.join(row['raw_text'][slice(*offsets)].split()) == ' '.join(row[role + '_raw'].split())
    assert source == original


def test_split_native_specification_position_requires_complete_source_bound_fields():
    source = fixture()
    original = copy.deepcopy(source)
    rows = reconstruct_engineering_rows(source)['rows']
    row = next((r for r in rows if r.get('position_raw') == '6'), None)
    assert row is not None
    assert row['mark_raw'] == 'Р 645 16-150/4-54,6 мм2 СКАТ'
    assert row['description_raw'] == 'Зажим ответвительный прокалывающий герметичный Р 645 16-150/4-54,6 мм2 СКАТ'
    assert (row['unit_raw'], row['quantity_raw'], row['status']) == ('шт', '4', 'readable')
    assert row['native_block_indices'] == [11, 12, 13]
    assert row['scope'] == 'support_type'
    assert row['parent_reference'] is None
    proof_spans = row['composite_proof']['source_text_spans']
    blocks = source['pages'][0]['native_text']['blocks']
    for role, spans in proof_spans.items():
        observed = ' '.join(blocks[span['native_block_index']]['text'][slice(*span['offsets'])].strip()
                            for span in spans)
        assert ' '.join(observed.split()) == ' '.join(row[role + '_raw'].split())
    unresolved = [issue for issue in reconstruct_engineering_rows(source)['issues']
                  if issue.get('code') == 'unparsed_table_position']
    assert {16, 17} <= {index for issue in unresolved for index in issue['native_block_indices']}
    assert not any(candidate.get('position_raw') == '9' for candidate in rows)
    assert source == original


def test_hash_bound_visual_split_correction_recovers_row_nine(tmp_path):
    import hashlib
    from PIL import Image

    source = fixture()
    source['document']['sha256'] = 'a' * 64
    page = source['pages'][0]
    render_path = tmp_path / 'render.png'
    render = Image.new('RGB', (20, 20), 'white')
    render.save(render_path)
    crop_path = tmp_path / 'crop.png'
    render.crop((2, 2, 10, 10)).save(crop_path)
    blocks = page['native_text']['blocks']
    mark_block, description_block = blocks[16], blocks[17]

    def span(block_index, value):
        raw = blocks[block_index]['text']
        start = raw.index(value)
        return {'native_block_index': block_index, 'offsets': [start, start + len(value)]}

    values = {'position_raw': '9', 'mark_raw': 'ICA8P Terminator черная',
              'description_raw': 'Лента изоляционная 0,21х19 мм L=30 см',
              'unit_raw': 'шт', 'quantity_raw': '4'}
    source_spans = {
        'position_raw': [span(16, '9')],
        'mark_raw': [span(16, 'ICA8P Terminator'), span(17, 'черная')],
        'description_raw': [span(17, values['description_raw'])],
        'unit_raw': [span(17, 'шт')],
        'quantity_raw': [span(17, '4')],
    }
    scale = page['render']['dpi'] / 72
    bounds = [blocks[index]['bbox_pt'] for index in (16, 17)]
    bbox_px = [min(b[0] for b in bounds) * scale, min(b[1] for b in bounds) * scale,
               max(b[2] for b in bounds) * scale, max(b[3] for b in bounds) * scale]
    correction = {
        'document_sha256': source['document']['sha256'], 'page': 48,
        'field_key': 'logical_table.native_specification_split',
        'native_block_indices': [16, 17],
        'raw_text': mark_block['text'] + description_block['text'], 'bbox_px': bbox_px,
        'dpi': page['render']['dpi'], 'render_sha256': hashlib.sha256(render_path.read_bytes()).hexdigest(),
        'normalized_value': values, 'source_text_spans': source_spans,
        'crop_path': str(crop_path), 'crop_bbox_px': [2, 2, 10, 10],
        'crop_sha256': hashlib.sha256(crop_path.read_bytes()).hexdigest(),
        'method': 'synthetic_contract_test',
    }
    page['render']['path'] = str(render_path)
    rows = reconstruct_engineering_rows(source, visual_corrections=[correction])['rows']
    row = next((candidate for candidate in rows if candidate.get('position_raw') == '9'), None)
    assert row is not None
    assert row['mark_raw'] == values['mark_raw']
    assert row['description_raw'] == values['description_raw']
    assert (row['unit_raw'], row['quantity_raw'], row['status']) == ('шт', '4', 'readable')
    assert row['native_block_indices'] == [16, 17]
    assert row['parent_reference'] is None
    invalid_corrections = [
        {**correction, 'crop_sha256': '0' * 64},
        {**correction, 'native_block_indices': [16, '17']},
        {**correction, 'crop_path': None},
    ]
    for invalid in invalid_corrections:
        rejected_rows = reconstruct_engineering_rows(source, visual_corrections=[invalid])['rows']
        assert not any(candidate.get('position_raw') == '9' for candidate in rejected_rows)


def test_overlapping_blocks_need_a_divider_and_a_quantity_in_the_quantity_column():
    source = fixture()
    words = [
        (631.3, 327.6, 636.3, 338.6, '9', 16, 0, 0),
        (662.1, 320.6, 686.9, 331.6, 'ICA8P', 16, 1, 0),
        (691.4, 320.6, 739.7, 331.6, 'Terminator', 16, 1, 1),
        (684.8, 332.4, 716.3, 343.4, 'черная', 17, 0, 0),
        *((760 + 20*i, 326.9, 775 + 20*i, 337.9, word, 17, 1, i)
          for i, word in enumerate('Лента изоляционная 0,21х19 мм L=30 см'.split())),
        (980.5, 327.6, 993.7, 338.6, 'шт', 17, 2, 0),
        (1019.6, 327.6, 1025.4, 338.6, '4', 17, 3, 0),
        (1122.6, 327.6, 1152.6, 338.6, '13752*', 17, 4, 0),
    ]
    divider = [(755.46, 253.16, 343.82)]
    def position_nine(word_boxes, rules):
        rows = reconstruct_engineering_rows(source, native_layout=lambda _: (word_boxes, rules))['rows']
        return [r for r in rows if r.get('position_raw') == '9']

    assert position_nine(words, divider)
    assert not position_nine(words, [])
    misplaced = [((1060., w[1], 1066., *w[3:]) if w[5:7] == (17, 3) else w) for w in words]
    assert not position_nine(misplaced, divider)


def test_project_7161756_recovers_overlapping_native_material_from_original(tmp_path):
    from contextlib import closing
    from openpyxl import load_workbook
    from ai36_pdf.cli import main

    root = Path(__file__).resolve().parents[1]
    pdf = root / 'artifacts/deliveries/batch5_20261103.v1/incoming/7161756/source.pdf'
    if not pdf.is_file():
        pytest.skip('original 7161756 PDF required')
    templates = root / 'artifacts/templates'
    output = tmp_path / 'run'
    assert main(['run', '--project', '--pdf', str(pdf), '--pdf-only', '--without-llm',
                 '--template', str(templates/'canonical_blank.v11.xlsx'),
                 '--profile', str(templates/'canonical_template_profile.v11.json'), '--output', str(output)]) == 0
    with closing(load_workbook(output/'project.xlsx')) as workbook:
        rows = list(workbook['Материалы'].rows)[1:]
        found = [r for r in rows if 'ICA8P Terminator' in str(r[2].value)]
        assert len(found) == 1
        row, = found
        assert str(row[2].value).startswith('ICA8P Terminator черная — Лента изоляционная')
        assert row[3].value == 4 and row[3].data_type == 'n' and row[4].value == 'шт'
        assert row[5].value == 'Страницы PDF: 48' and row[7].value is None
        assert len(rows) == 8 and not any('F207' in str(r[2].value) for r in rows)
    audit = json.loads((output/'project.project.json').read_bytes())
    item, = [m for m in audit['project_materials'] if 'ICA8P Terminator' in m['mark']]
    assert {'p48:native_text:16', 'p48:native_text:17', 'p48:native_text:59'} <= set(item['refs'])
    proof, = item['layout_proofs']
    assert proof['page'] == 48 and 755 < proof['native_word_geometry']['divider_pt'][0] < 756


def test_punctuation_description_continuation_preserves_source_offsets():
    source = fixture()
    original = copy.deepcopy(source)
    rows = reconstruct_engineering_rows(source)['rows']
    row = next((r for r in rows if r.get('position_raw') == '7'), None)
    assert row is not None
    assert row['mark_raw'] == 'IEK CTG20-25-K02-050-1'
    assert row['description_raw'] == 'Труба гофрированная ПНД D=25 мм с зондом легкая ;'
    assert (row['unit_raw'], row['quantity_raw'], row['status']) == ('м', '1,5', 'readable')
    assert row['native_block_indices'] == [14]
    assert row['scope'] == 'support_type'
    assert row['parent_reference'] is None
    for role, offsets in row['composite_proof']['source_text_offsets'].items():
        assert ' '.join(row['raw_text'][slice(*offsets)].split()) == ' '.join(row[role + '_raw'].split())
    assert source == original


@pytest.mark.parametrize('replacement', ['123', '---', ''])
def test_description_without_letters_is_not_promoted(replacement):
    source = fixture()
    block = source['pages'][0]['native_text']['blocks'][14]
    block['text'] = block['text'].replace('Труба гофрированная ПНД', replacement).replace('D=25 мм с зондом легкая', '')
    rows = reconstruct_engineering_rows(source)['rows']
    assert not any(r.get('position_raw') == '7' for r in rows)


def test_fractional_piece_count_is_review_not_readable():
    rows = reconstruct_engineering_rows(fixture())['rows']
    row = next((r for r in rows if r.get('mark_raw') == 'F207'), None)
    assert row is not None
    assert row['quantity_raw'] == '0,16'
    assert row['status'] == 'ambiguous'
    assert row['parent_reference'] is None


@pytest.mark.parametrize('fault', ['no_header', 'unknown_column', 'double_unit', 'double_quantity', 'two_positions'])
def test_ambiguous_composite_specification_is_not_promoted(fault):
    source = fixture()
    blocks = source['pages'][0]['native_text']['blocks']
    if fault == 'no_header':
        blocks[58]['text'] = 'Неизвестная таблица'
    elif fault == 'unknown_column':
        blocks[58]['text'] += '\nСкладской остаток'
    elif fault == 'double_unit':
        blocks[7]['text'] = blocks[7]['text'].replace('упак\n', 'шт\nупак\n')
    elif fault == 'double_quantity':
        blocks[7]['text'] = blocks[7]['text'].replace('0,08\n-', '0,08\n2\n-')
    else:
        blocks[7]['text'] = blocks[7]['text'].replace('NC 20.1\n', 'NC 20.1\n3\nB2\n')
    result = reconstruct_engineering_rows(source)
    assert not any(r.get('mark_raw') == 'NC 20.1' and r['status'] == 'readable' for r in result['rows'])
    assert result['issues']
