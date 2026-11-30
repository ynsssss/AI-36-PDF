import importlib
import json
import unittest
from pathlib import Path


def parse(document):
    return importlib.import_module('ai36_pdf.engineering_items').extract_engineering_items(document)


def block(text, x, y, width=80):
    return {'text': text, 'bbox_px': [x, y, x + width, y + 20]}


def test_table_keeps_unknown_marks_and_quantity_column_not_next_position():
    blocks = [block('Ведомость объемов работ', 100, 0),
              block('Наименование', 100, 40), block('Ед. изм.', 500, 40),
              block('Кол-во', 600, 40), block('Монтаж спусков заземления', 100, 90, 300),
              block('шт', 500, 90), block('7', 600, 90), block('7', 20, 130),
              block('Неизвестный материал QZ', 100, 130, 300), block('шт', 500, 130)]
    result = parse({'pages': [{'page': 99, 'ocr': {'blocks': blocks}}]})
    row = next(i for i in result['items'] if 'Монтаж спусков' in i['raw_text'])
    assert row['quantity_raw'] == '7'
    assert 7 not in row['block_indices']
    assert any('QZ' in i['raw_text'] and i['quantity_raw'] is None for i in result['items'])
    json.dumps(result, allow_nan=False)


def test_full_ocr_regression_every_table_body_block_has_evidence():
    source = Path(__file__).resolve().parents[1] / 'artifacts/aisks/havan/full_ocr/extracted_document.json'
    if not source.exists():
        raise unittest.SkipTest('Optional full OCR fixture unavailable')
    document = json.loads(source.read_text())
    result = parse(document)
    for number, start, end in [(23,8,70),(24,22,42),(26,15,39),(27,12,76),(28,9,44),(30,8,70)]:
        blocks = next(p for p in document['pages'] if p['page'] == number)['ocr']['blocks']
        covered = {b for i in result['items'] if i['page'] == number for b in i['block_indices']}
        # Only the table's horizontal extent, not drawing annotations.
        left = {23:100,24:1100,26:100,27:1280,28:1300,30:100}[number]
        assert {i for i in range(start,end+1) if blocks[i]['bbox_px'][0] >= left} <= covered
    rows = [i for i in result['items'] if 'Монтаж спусков заземления' in i['raw_text']]
    assert {i['quantity_raw'] for i in rows} == {'7','1'}
    assert all(i['status'] == 'conflicting_evidence' for i in rows)
    assert any(i['mark_raw'] == 'ES1500' and i['quantity_raw'] == '1' and i['parent_reference'] == 'support:plan:1' for i in result['items'])
    assert any(i['mark_raw'] == 'PA 25' and i['parent_reference'] == 'support:plan:2' for i in result['items'])
    assert any(i['item_kind'] == 'coordinate_pair' and i['crs'] is None for i in result['items'])
    assert result == parse(document)
    json.dumps(result, allow_nan=False)


def test_duplicate_work_conflicts_are_generic_not_grounding_only():
    pages = []
    for page, quantity in [(101, '2'), (202, '9')]:
        pages.append({'page': page, 'ocr': {'blocks': [
            block('Ведомость объемов работ', 100, 0),
            block('Наименование', 100, 40), block('Ед. изм.', 500, 40),
            block('Кол-во', 600, 40), block('Монтаж неизвестного оборудования', 100, 90, 300),
            block('шт', 500, 90), block(quantity, 600, 90)]}})
    result = parse({'pages': pages})
    assert len(result['issues']) == 1
    assert all(i['status'] == 'conflicting_evidence' for i in result['items'])


def test_signed_coordinates_unique_local_column_and_ds_intervals():
    blocks = [block('План трассы', 0, 0), block('№1 П11', 100, 50),
              block('№2 П11', 300, 50), block('X=-12.5', 100, 100),
              block('Y=+33.25', 100, 130), block('ds ds', 100, 180)]
    result = parse({'pages': [{'page': 42, 'ocr': {'blocks': blocks}}]})
    pair = next(i for i in result['items'] if i['item_kind'] == 'coordinate_pair')
    assert (pair['x_raw'], pair['y_raw'], pair['crs']) == ('-12.5', '+33.25', None)
    assert pair['parent_reference'] == 'support:plan:1'
    glyph = next(i for i in result['items'] if i['item_kind'] == 'ds_glyph')
    assert [(s['start'], s['end']) for s in glyph['source_intervals']] == [(0,2), (3,5)]


def test_nonfinite_pixel_evidence_is_not_emitted():
    result = parse({'pages': [{'page': 1, 'ocr': {'blocks': [
        {'text': 'bad', 'bbox_px': [0, 0, float('inf'), 20]}]}}]})
    assert result['items'] == []
    assert result['issues'][0]['code'] == 'invalid_bbox'
    json.dumps(result, allow_nan=False)


def test_ocr_letter_in_quantity_column_is_not_readable_numeric_quantity():
    result = parse({'pages': [{'page': 5, 'ocr': {'blocks': [
        block('Спецификация изделий', 100, 0), block('Наименование', 100, 40),
        block('Ед. изм.', 500, 40), block('Кол-во', 600, 40),
        block('Зажим плашечный ПС-1-1', 100, 90, 300), block('шт', 500, 90), block('с', 600, 90)]}}]})
    item = result['items'][0]
    assert item['quantity_raw'] == 'с'
    assert item['status'] == 'ambiguous'
    assert item['mark_raw'] == 'ПС-1-1'


def table_with_rows(rows, page=77):
    blocks = [block('Ведомость объемов работ', 100, 0),
              block('Наименование', 100, 40), block('Ед. изм.', 500, 40),
              block('Кол-во', 600, 40)]
    for y, text, cells in rows:
        blocks.append(block(text, 100, y, 300))
        for value, x in cells:
            blocks.append(block(value, x, y))
    return {'pages': [{'page': page, 'ocr': {'blocks': blocks}}]}


def test_table_furniture_fragments_are_diagnostics_not_items():
    result = parse(table_with_rows([
        (90, 'Монтаж спусков заземления', [('шт', 500), ('7', 600)]),
        (150, '-', []), (210, '|Дата', []), (270, 'Иесниченко ИН.', []),
        (330, 'Кабель', []), (390, 'Неизвестный узел QZ', []),
    ]))
    texts = [i['raw_text'] for i in result['items']]
    assert 'Монтаж спусков заземления шт 7' in texts
    assert 'Кабель' in texts and 'Неизвестный узел QZ' in texts
    assert not {'-', '|Дата', 'Иесниченко ИН.'} & set(texts)
    diagnosed = {d['raw_text']: d for d in result['diagnostics']}
    assert diagnosed['-']['diagnostic_code'] == 'punctuation_only'
    assert diagnosed['|Дата']['diagnostic_code'] == 'title_block_label'
    assert diagnosed['Иесниченко ИН.']['diagnostic_code'] == 'signature_only'
    assert diagnosed['|Дата']['page'] == 77
    assert diagnosed['|Дата']['block_indices'] and diagnosed['|Дата']['bbox_px']
    assert result['issues'] == []
    json.dumps(result, allow_nan=False)


def test_furniture_filter_keeps_units_quantities_and_marks():
    result = parse(table_with_rows([
        (90, 'Дата', [('шт', 500), ('2', 600)]), (150, 'Изм.', [('шт', 500)]),
        (210, 'Лист', []), (270, 'Установка опоры', [('шт', 500), ('1', 600)]),
    ]))
    texts = [i['raw_text'] for i in result['items']]
    assert 'Дата шт 2' in texts and 'Изм. шт' in texts
    assert 'Лист' in texts and 'Установка опоры шт 1' in texts
    assert result['diagnostics'] == []


def load_tests(loader, tests, pattern):
    return unittest.TestSuite(unittest.FunctionTestCase(value) for key, value in sorted(globals().items())
                              if key.startswith('test_') and callable(value))
