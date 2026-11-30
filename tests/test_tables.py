import unittest

from ai36_pdf import tables


class TableTests(unittest.TestCase):
    def test_explicit_grid_preserves_raw_tokens_and_wraps_inside_cell(self):
        blocks = [
            {'text': 'Подвес', 'bbox_px': [10, 10, 70, 20], 'score': .95},
            {'text': 'провода', 'bbox_px': [10, 25, 80, 35], 'score': .9},
            {'text': 'м', 'bbox_px': [110, 20, 120, 30], 'score': .99},
            {'text': '40', 'bbox_px': [160, 20, 180, 30], 'score': .99},
        ]
        layout = {'table_id': 'works', 'x_edges': [0, 100, 150, 200],
                  'y_edges': [0, 50], 'columns': [
                      {'key': 'name', 'type': 'text'}, {'key': 'unit', 'type': 'unit'},
                      {'key': 'quantity', 'type': 'decimal'}]}
        result = tables.reconstruct_table(blocks, layout)
        self.assertEqual(result['logical_rows'][0]['values'], {'name': 'Подвес\nпровода', 'unit': 'м', 'quantity': '40'})
        self.assertEqual(result['raw_cells'][0]['block_indices'], [0, 1])
        self.assertEqual(result['raw_cells'][0]['raw_blocks'], blocks[:2])
        self.assertEqual(result['status'], 'review_required')

    def test_orders_cells_and_reports_empty_cells_without_inventing_values(self):
        layout = {'table_id': 'works', 'x_edges': [0, 100, 200],
                  'y_edges': [0, 50, 100], 'columns': [
                      {'key': 'name', 'type': 'text'}, {'key': 'quantity', 'type': 'decimal'}]}
        blocks = [
            {'text': '2', 'bbox_px': [150, 60, 160, 70], 'score': .91},
            {'text': 'B', 'bbox_px': [10, 60, 20, 70], 'score': .92},
            {'text': 'A', 'bbox_px': [10, 10, 20, 20], 'score': .93},
        ]
        result = tables.reconstruct_table(blocks, layout)
        self.assertEqual([row['values'] for row in result['logical_rows']], [
            {'name': 'A', 'quantity': ''}, {'name': 'B', 'quantity': '2'}])
        self.assertEqual([cell['block_indices'] for cell in result['raw_cells']],
                         [[2], [], [1], [0]])

    def test_outside_and_straddling_grid_are_retained_as_review_issues(self):
        layout = {'table_id': 'works', 'x_edges': [0, 100, 200],
                  'y_edges': [0, 50], 'columns': [
                      {'key': 'name', 'type': 'text'}, {'key': 'quantity', 'type': 'decimal'}]}
        blocks = [
            {'text': '40', 'bbox_px': [150, 10, 170, 20], 'score': .9},
            {'text': 'ambiguous', 'bbox_px': [90, 10, 110, 20], 'score': .9},
            {'text': 'outside', 'bbox_px': [210, 10, 230, 20], 'score': .9},
        ]
        result = tables.reconstruct_table(blocks, layout)
        self.assertEqual(result['logical_rows'][0]['values'], {'name': '', 'quantity': '40'})
        self.assertEqual([item['block_index'] for item in result['unassigned_blocks']], [1, 2])
        self.assertEqual([item['block'] for item in result['unassigned_blocks']], blocks[1:])
        self.assertEqual(result['status'], 'review_required')
        self.assertTrue(result['issues'])

    def test_invalid_layout_or_block_is_rejected_not_silently_mapped(self):
        layout = {'table_id': 'works', 'x_edges': [0, 100, 200],
                  'y_edges': [0, 50], 'columns': [
                      {'key': 'name', 'type': 'text'}, {'key': 'quantity', 'type': 'decimal'}]}
        bad_layouts = [
            {**layout, 'x_edges': [0, 100, 100]},
            {**layout, 'columns': [{'key': 'name', 'type': 'text'}]},
            {**layout, 'columns': [{'key': 'name', 'type': 'text'}] * 2},
            {**layout, 'y_edges': [0]},
        ]
        for bad in bad_layouts:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                tables.reconstruct_table([], bad)
        with self.assertRaises(ValueError):
            tables.reconstruct_table([{'text': '40', 'bbox_px': [10, 20, 5, 30]}], layout)

    def test_invalid_decimal_is_preserved_for_review(self):
        layout = {'table_id': 'works', 'x_edges': [0, 100],
                  'y_edges': [0, 50], 'columns': [{'key': 'quantity', 'type': 'decimal'}]}
        blocks = [{'text': '7?', 'bbox_px': [10, 10, 20, 20], 'score': .99}]
        result = tables.reconstruct_table(blocks, layout)
        self.assertEqual(result['logical_rows'][0]['values']['quantity'], '7?')
        self.assertTrue(any(issue['code'] == 'INVALID_DECIMAL' for issue in result['issues']))
        self.assertEqual(result['status'], 'review_required')


if __name__ == '__main__':
    unittest.main()
