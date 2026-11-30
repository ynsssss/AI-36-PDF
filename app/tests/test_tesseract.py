import subprocess
from unittest.mock import patch

import pytest
from PIL import Image

from ai36pipe.ocr.tesseract import ProjectTesseract, parse_tesseract_tsv

HEADER = 'level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n'


def test_words_merge_within_description_not_across_table_columns():
    tsv = HEADER
    for n, (left, width, text) in enumerate([(10, 50, 'Зажим'), (65, 100, 'ПС-1-1'),
                                             (250, 30, 'шт'), (350, 15, '1')], 1):
        tsv += f'5\t1\t1\t1\t1\t{n}\t{left}\t20\t{width}\t20\t95\t{text}\n'
    blocks = parse_tesseract_tsv(tsv)
    assert [b['text'] for b in blocks] == ['Зажим ПС-1-1', 'шт', '1']
    assert blocks[0]['bbox_px'] == [10, 20, 165, 40]
    assert blocks[0]['score'] == .95


def test_quotes_in_recognized_words_are_literal_not_tsv_quoting():
    tsv = HEADER
    tsv += '5\t1\t1\t1\t1\t1\t10\t20\t80\t20\t95\t"фаза-нуль\n'
    tsv += '5\t1\t1\t1\t2\t1\t350\t70\t15\t20\t95\t1\n'
    result = parse_tesseract_tsv(tsv)
    assert [b['text'] for b in result] == ['"фаза-нуль', '1']
    assert not any('\t' in b['text'] or '\n' in b['text'] for b in result)


def test_header_columns_stop_merging_even_when_word_gap_is_small():
    tsv = HEADER
    for line, y, words in [
            (0, 0, [(240, 45, 'Ведомость'), (310, 40, 'объемов'), (355, 35, 'работ')]),
            (1, 20, [(40, 80, 'Обозначение'), (150, 100, 'Наименование'),
                     (300, 30, 'Ед.'), (370, 40, 'Кол.')]),
            (2, 70, [(40, 95, 'ABC-12'), (150, 145, 'Шкаф'),
                     (310, 15, 'шт'), (390, 10, '2')])]:
        for n, (left, width, text) in enumerate(words, 1):
            tsv += f'5\t1\t1\t1\t{line}\t{n}\t{left}\t{y}\t{width}\t20\t95\t{text}\n'
    result = parse_tesseract_tsv(tsv)
    assert [b['text'] for b in result if b['bbox_px'][1] == 70] == ['ABC-12', 'Шкаф', 'шт', '2']
    assert [b['text'] for b in result if b['bbox_px'][1] == 0] == ['Ведомость объемов работ']


def test_adapter_calls_local_tesseract_with_cyrillic_and_geometry(tmp_path):
    image = tmp_path / 'page.png'
    Image.new('RGB', (100, 200), 'white').save(image)
    tsv = HEADER + '5\t1\t1\t1\t1\t1\t10\t20\t30\t10\t90\tП11\n'
    with patch('ai36pipe.ocr.tesseract.subprocess.run',
               return_value=subprocess.CompletedProcess([], 0, stdout=tsv, stderr='')) as run:
        blocks = ProjectTesseract().recognize(
            image, page=1, config={'languages': 'rus+eng', 'psm': 11})
    command = run.call_args.args[0]
    assert command[0] == 'tesseract'
    assert command[-6:] == ['-l', 'rus+eng', '--psm', '11', 'tsv']
    assert blocks[0]['text'] == 'П11' and blocks[0]['bbox_px'] == [10, 20, 40, 30]


def test_unsupported_language_config_is_not_silently_replaced(tmp_path):
    """The adapter must pass the configured languages through, whatever they are."""
    image = tmp_path / 'page.png'
    Image.new('RGB', (10, 20), 'white').save(image)
    with patch('ai36pipe.ocr.tesseract.subprocess.run') as run:
        ProjectTesseract().recognize(image, page=1,
                                     config={'languages': 'deu', 'psm': 6})
    assert run.call_args.args[0][-6:] == ['-l', 'deu', '--psm', '6', 'tsv']
