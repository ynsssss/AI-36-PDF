import unittest


def b(text, y):
    return {'text': text, 'bbox_px': [100, y, 900, y+25], 'score': .95}


class NarrativeEquipmentTests(unittest.TestCase):
    def test_wrapped_cabinet_has_explicit_local_parent_but_no_invented_quantity(self):
        from ai36_pdf.narrative_equipment import extract_narrative_equipment
        extracted = {'pages': [{'page': 91, 'ocr': {'status': 'success', 'blocks': [
            b('Монтаж выносного щита учета НКУ-ЩУ-3-4 470х300х180 мм IP54 на', 100),
            b('концевой опоре №2 в соответствии с типовым проектом', 130)]}}]}
        result = extract_narrative_equipment(extracted)
        self.assertEqual(len(result['items']), 1)
        item = result['items'][0]
        self.assertEqual(item['parent_reference'], 'support:plan:2')
        self.assertEqual(item['mark_raw'], 'НКУ-ЩУ-3-4 470х300х180 мм IP54')
        self.assertIsNone(item['quantity_raw'])
        self.assertEqual(item['block_indices'], [0, 1])
        self.assertEqual(item['page'], 91)

    def test_unrelated_distant_support_label_does_not_bind_equipment(self):
        from ai36_pdf.narrative_equipment import extract_narrative_equipment
        result = extract_narrative_equipment({'pages': [{'page': 4, 'ocr': {'status': 'success', 'blocks': [
            b('Монтаж щита учета НКУ-ЩУ-3-4 на', 100), b('опоре №2', 600)]}}]})
        self.assertIsNone(result['items'][0]['parent_reference'])

    def test_explicit_existing_parent_does_not_become_plan_identifier(self):
        from ai36_pdf.narrative_equipment import extract_narrative_equipment
        result = extract_narrative_equipment({'pages': [{'page': 1, 'ocr': {'status': 'success', 'blocks': [
            b('Монтаж щита учета НКУ-ЩУ-3-4 на существующей опоре №78', 100)]}}]})
        self.assertEqual(result['items'][0]['parent_reference'], 'support:existing:78')


if __name__ == '__main__':
    unittest.main()
