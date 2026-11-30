import unittest

from ai36_pdf.logical_engineering_rows import reconstruct_engineering_rows


def block(text, x, y, width=50):
    return {'text': text, 'bbox_px': [x, y, x + width, y + 10]}


class LogicalRowsTests(unittest.TestCase):
    def test_differing_numeric_ocr_readings_are_not_silently_accepted(self):
        blocks = [block('Спецификация',100,0), block('Поз',0,30),
                  block('Наименование',100,30,100), block('Ед.',300,30), block('Кол.',370,30),
                  block('1',10,70,5), block('Труба',100,70), block('м',310,70,15), block('15',390,70,20)]
        prior = {'text':'1,5','bbox_px':[390,70,410,80]}
        page = {'page':11,'ocr':{'blocks':blocks,'config':{'region_refinements':[{'prior_numeric_evidence':[prior]}]}}}
        row = reconstruct_engineering_rows({'pages':[page]})['rows'][0]
        self.assertEqual(row['status'],'conflicting_ocr_quantity')
        self.assertEqual(row['quantity_evidence'][0]['prior_readings'][0]['raw_text'],'1,5')

    def test_missing_quantity_is_not_position_or_mass(self):
        blocks = [block('Спецификация', 100, 0), block('Поз', 0, 30),
                  block('Наименование', 100, 30, 100), block('Ед.', 300, 30),
                  block('Кол.', 370, 30), block('Масса', 440, 30),
                  block('8', 10, 70, 5), block('Опора', 100, 70),
                  block('шт', 310, 70, 15), block('25', 460, 70)]
        row = reconstruct_engineering_rows({'pages': [{'page': 400, 'ocr': {'blocks': blocks}}]})['rows'][0]
        self.assertIsNone(row['quantity_raw'])
        self.assertEqual(row['quantity_evidence'], [])
        self.assertEqual(row['status'], 'ambiguous')

    def test_real_refined_fixture_when_available(self):
        import json
        import os
        from pathlib import Path
        fixture = Path(os.environ.get('HAVAN_LOGICAL_ROWS_FIXTURE', 'artifacts/aisks/havan/full_ocr/havan_filled.v9.refined_extracted_document.json'))
        if not fixture.exists():
            self.skipTest('Set HAVAN_LOGICAL_ROWS_FIXTURE to the optional refined Havan OCR JSON')
        source = json.loads(fixture.read_text())
        result = reconstruct_engineering_rows(source)
        by_page = {p: [r for r in result['rows'] if r['page'] == p] for p in (23, 24, 26, 27, 28, 30)}
        self.assertEqual([r['quantity_raw'] for r in by_page[24]], ['1', '2', '2', '1', '1', '1', '2'])
        self.assertEqual(len(by_page[28]), 11)
        for p in (23, 30):
            downlead = [r for r in by_page[p] if 'Монтаж спусков' in r['description_raw']]
            # v9 preserves the earlier 7 versus refined 1 on p23. Do not erase
            # that disagreement merely because the newer raw token is numeric.
            status = 'conflicting_ocr_quantity' if p == 23 else 'readable'
            self.assertEqual([(r['quantity_raw'], r['status']) for r in downlead], [('1', status)])
            if p == 23:
                self.assertEqual(downlead[0]['quantity_evidence'][0]['prior_readings'][0]['raw_text'], '7')
            measured = [r for r in by_page[p] if 'растекания тока' in r['description_raw']][0]
            self.assertIn('заземлителя', measured['description_raw'])
        self.assertEqual(len(by_page[26]), 4)
        for row in by_page[26]:
            self.assertIsNone(row['quantity_raw'])
            self.assertTrue(all(e['category_raw'] for e in row['quantity_evidence']))
        self.assertIn('Круг', by_page[26][0]['mark_raw'])
        self.assertNotIn('Круг', by_page[26][0]['description_raw'])
        self.assertLess(len(result['rows']), 65)
        for row in result['rows']:
            self.assertIsNone(row['parent_reference'])
            original = next(p for p in source['pages'] if p['page'] == row['page'])['ocr']['blocks']
            for index in row['block_indices']:
                self.assertIn(original[index]['text'].strip(), row['raw_text'])
        # Page identity has no influence on reconstruction.
        import copy
        changed = copy.deepcopy(source)
        for page in changed['pages']:
            page['page'] += 1000
        remapped = reconstruct_engineering_rows(changed)['rows']
        self.assertEqual(len(remapped), len(result['rows']))
        self.assertEqual([r['quantity_raw'] for r in remapped], [r['quantity_raw'] for r in result['rows']])

    def test_multiline_designation_and_mass_are_separate(self):
        blocks = [block('Спецификация', 100, 0), block('Поз', 0, 30),
                  block('Обозначение', 40, 30, 80), block('Наименование', 150, 30, 100),
                  block('Ед.', 300, 30), block('Кол.', 370, 30), block('Масса', 440, 30),
                  block('1', 10, 70, 5), block('ABC-12', 40, 60),
                  block('IP54', 40, 75), block('Шкаф', 150, 70),
                  block('шт', 310, 70, 15), block('2', 390, 70, 5),
                  block('15', 460, 70, 10), block('учета', 150, 85)]
        result = reconstruct_engineering_rows({'pages': [{'page': 913, 'ocr': {'blocks': blocks}}]})
        self.assertEqual(len(result['rows']), 1)
        row = result['rows'][0]
        self.assertEqual(row['quantity_raw'], '2')
        self.assertEqual(row['description_raw'], 'Шкаф учета')
        self.assertEqual(row['mark_raw'], 'ABC-12 IP54')
        self.assertEqual(row['page'], 913)
        self.assertEqual(row['parent_reference'], None)
        self.assertIn(14, row['block_indices'])


if __name__ == '__main__':
    unittest.main()
