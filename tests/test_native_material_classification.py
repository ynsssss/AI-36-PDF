"""Native table classification must use the native evidence namespace."""
import pytest

from ai36_pdf.material_bindings import _association


def case(source='native_text'):
    blocks = [{'text': 'A1', 'bbox_pt': [10, 30, 40, 40]},
              {'text': 'Поддерживающий зажим', 'bbox_pt': [50, 30, 160, 40]}]
    pages = {1: {'page': 1, 'render': {'dpi': 144}, 'native_text': {'blocks': blocks}}}
    cited = [{'page': 1, 'source': source, 'block_index': i, 'text': b['text']}
             for i, b in enumerate(blocks)]
    row = {'page': 1, 'status': 'readable', 'evidence_source': 'native_text',
           'native_block_indices': [0, 1], 'block_indices': [],
           'mark_raw': 'A1', 'description_raw': 'Поддерживающий зажим'}
    return {'description_raw': 'Поддерживающий зажим'}, cited, pages, row


def test_native_aligned_row_classification():
    item, cited, pages, row = case()
    rule, proof = _association(item, 'A1', 'supporting', cited, pages, [row])
    assert rule == 'aligned_logical_table_row'
    assert proof == cited


def test_native_composite_classification_revalidates_source_row():
    from ai36_pdf.logical_engineering_rows import reconstruct_engineering_rows
    from test_native_composite_specifications import fixture
    source = fixture()
    page = source['pages'][0]
    page['native_text']['blocks'][7]['text'] = page['native_text']['blocks'][7]['text'].replace('Скрепа для ленты', 'Скоба для ленты')
    row = next(r for r in reconstruct_engineering_rows(source)['rows'] if r.get('mark_raw') == 'NC 20.1')
    cited = [{'page': 48, 'source': 'native_text', 'block_index': 7,
              'text': page['native_text']['blocks'][7]['text']}]
    item = {'description_raw': row['description_raw']}
    rule, proof = _association(item, 'NC20.1', 'coupling', cited, {48: page}, [row])
    assert rule == 'native_composite_table_row'
    assert proof == cited
    row['composite_proof']['source_text_offsets']['mark'] = [0, 1]
    assert _association(item, 'NC20.1', 'coupling', cited, {48: page}, [row]) == (None, [])


def test_split_native_composite_classification_revalidates_all_source_blocks():
    import copy
    import json
    from pathlib import Path
    from ai36_pdf.logical_engineering_rows import reconstruct_engineering_rows
    from ai36_pdf.material_bindings import _mark

    saved = json.loads((Path(__file__).parent / 'fixtures/native_specification_7161756_p48.json').read_text())
    page = saved['page']
    source = {'document': {'sha256': saved['document_sha256']}, 'pages': [page]}
    row = next(r for r in reconstruct_engineering_rows(source)['rows'] if r.get('position_raw') == '6')
    cited = [{'page': 48, 'source': 'native_text', 'block_index': index,
              'text': page['native_text']['blocks'][index]['text']} for index in row['native_block_indices']]
    item = {'description_raw': row['description_raw']}
    rule, proof = _association(item, _mark(row['mark_raw']), 'contact', cited, {48: page}, [row])
    assert rule == 'native_composite_table_row'
    assert proof == cited
    assert _association(item, _mark(row['mark_raw']), 'contact', cited[:-1], {48: page}, [row]) == (None, [])
    tampered = copy.deepcopy(row)
    tampered['composite_proof']['source_text_spans']['mark'][0]['offsets'] = [0, 1]
    assert _association(item, _mark(row['mark_raw']), 'contact', cited, {48: page}, [tampered]) == (None, [])


@pytest.mark.parametrize('fault', ['wrong_namespace', 'unaligned', 'foreign_mark', 'uncited', 'missing_dpi'])
def test_native_alignment_rejects_bad_evidence(fault):
    item, cited, pages, row = case()
    if fault == 'wrong_namespace':
        for record in cited:
            record['source'] = 'ocr'
    elif fault == 'unaligned':
        pages[1]['native_text']['blocks'][1]['bbox_pt'] = [50, 50, 160, 60]
    elif fault == 'foreign_mark':
        row['description_raw'] += ' B2'
    elif fault == 'uncited':
        cited = cited[:1]
    elif fault == 'missing_dpi':
        pages[1]['render'] = {}
    assert _association(item, 'A1', 'supporting', cited, pages, [row]) == (None, [])
