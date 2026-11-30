import copy
import json
import tempfile
import unittest
from pathlib import Path

from PIL import Image


class OCRRefinementTests(unittest.TestCase):
    def test_region_keeps_page_coordinates_and_original_outside_evidence(self):
        from ai36_pdf.ocr_refinement import refine_ocr_regions
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            image = root / 'page.png'
            Image.new('RGB', (200, 200), 'white').save(image)
            extracted = {'document': {'sha256': 'a'*64}, 'pages': [{'page': 1,
                'render': {'path': str(image), 'dpi': 150}, 'native_text': {'status': 'empty'},
                'ocr': {'status': 'success', 'config': {}, 'blocks': [
                    {'text': 'outside', 'score': .9, 'bbox_px': [5, 5, 30, 20]},
                    {'text': 'wrong', 'score': .5, 'bbox_px': [70, 80, 90, 100]}]},
                'classification': [], 'tables': []}], 'review_issues': []}
            original = copy.deepcopy(extracted)
            class Recognizer:
                config = {'text_det_limit_side_len': 640}
                def recognize(self, path, *, page, config):
                    with Image.open(path) as crop:
                        self.size = crop.size
                    return [{'text': 'quantity 1', 'score': .99, 'bbox_px': [20, 20, 40, 40]}]
            engine = Recognizer()
            result = refine_ocr_regions(extracted, [{'page': 1, 'bbox_px': [50, 60, 150, 160]}],
                                        output_dir=root / 'refined', recognizer=engine)
            self.assertEqual(extracted, original)
            self.assertEqual(engine.size, (100, 100))
            blocks = result['pages'][0]['ocr']['blocks']
            self.assertEqual({b['text'] for b in blocks}, {'outside', 'quantity 1'})
            quantity = next(b for b in blocks if b['text'] == 'quantity 1')
            self.assertEqual(quantity['bbox_px'], [70, 80, 90, 100])
            self.assertTrue((root / 'refined/region_0001.json').exists())
            self.assertEqual(len(result['pages'][0]['ocr']['config']['region_refinements']), 1)
            checkpoint = root / 'refined/region_0001.json'
            cached = json.loads(checkpoint.read_text())
            cached['blocks'][0]['text'] = 'tampered'
            checkpoint.write_text(json.dumps(cached))
            with self.assertRaisesRegex(ValueError, 'evidence integrity'):
                refine_ocr_regions(extracted, [{'page': 1, 'bbox_px': [50, 60, 150, 160]}],
                                   output_dir=root / 'refined', recognizer=engine)

    def test_tesseract_words_merge_within_description_not_across_table_columns(self):
        from ai36_pdf.ocr_refinement import parse_tesseract_tsv
        tsv = 'level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n'
        for n, (left, width, text) in enumerate([(10, 50, 'Зажим'), (65, 100, 'ПС-1-1'),
                                                (250, 30, 'шт'), (350, 15, '1')], 1):
            tsv += f'5\t1\t1\t1\t1\t{n}\t{left}\t20\t{width}\t20\t95\t{text}\n'
        blocks = parse_tesseract_tsv(tsv)
        self.assertEqual([b['text'] for b in blocks], ['Зажим ПС-1-1', 'шт', '1'])
        self.assertEqual(blocks[0]['bbox_px'], [10, 20, 165, 40])
        self.assertEqual(blocks[0]['score'], .95)

    def test_quotes_in_recognized_words_are_literal_not_tsv_quoting(self):
        from ai36_pdf.ocr_refinement import parse_tesseract_tsv
        tsv = 'level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n'
        tsv += '5\t1\t1\t1\t1\t1\t10\t20\t80\t20\t95\t"фаза-нуль\n'
        tsv += '5\t1\t1\t1\t2\t1\t350\t70\t15\t20\t95\t1\n'
        result = parse_tesseract_tsv(tsv)
        self.assertEqual([b['text'] for b in result], ['"фаза-нуль', '1'])
        self.assertFalse(any('\t' in b['text'] or '\n' in b['text'] for b in result))

    def test_header_columns_stop_merging_even_when_word_gap_is_small(self):
        from ai36_pdf.ocr_refinement import parse_tesseract_tsv
        tsv = 'level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n'
        for line,y,words in [(0,0,[(240,45,'Ведомость'),(310,40,'объемов'),(355,35,'работ')]),
                             (1,20,[(40,80,'Обозначение'),(150,100,'Наименование'),(300,30,'Ед.'),(370,40,'Кол.')]),
                             (2,70,[(40,95,'ABC-12'),(150,145,'Шкаф'),(310,15,'шт'),(390,10,'2')])]:
            for n,(left,width,text) in enumerate(words,1):
                tsv += f'5\t1\t1\t1\t{line}\t{n}\t{left}\t{y}\t{width}\t20\t95\t{text}\n'
        result = parse_tesseract_tsv(tsv)
        self.assertEqual([b['text'] for b in result if b['bbox_px'][1]==70],['ABC-12','Шкаф','шт','2'])
        self.assertEqual([b['text'] for b in result if b['bbox_px'][1]==0],['Ведомость объемов работ'])


if __name__ == '__main__':
    unittest.main()
