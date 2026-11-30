"""Automatic safe completion must retain ambiguity, not copy filled examples."""
import json
from pathlib import Path
import tempfile
import unittest

from ai36_pdf.candidates import _length_field


class LengthScopeTests(unittest.TestCase):
    def test_material_roll_is_not_a_route(self):
        text='Лента крепления F207 0,7x20 мм L=50 м'
        self.assertIsNone(_length_field(text,text.index('50')))
        text='Провод СИП-4 4х16 L=40м'
        self.assertEqual(_length_field(text,text.index('40')), 'length.route_km')


class CompletionTests(unittest.TestCase):
    def test_review_workbook_keeps_questions_and_raw_materials_as_text(self):
        from ai36_pdf.completion import write_review_workbook
        from openpyxl import load_workbook
        review={'questions':[{'cells':'Y6','question':'=not a formula','sources':[26]}],
                'rows':[{'row':6,'entity_id':'support:plan:1','description':'local support'}],
                'plan_bound_materials':[{'entity_id':'support:plan:1','mark':'ES1500',
                    'quantity':1,'evidence':[{'page':29,'raw_item':'ES1500-1'}]}],
                'cell_coverage':[],'unbound_materials':[]}
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'review.xlsx'
            write_review_workbook(path,review)
            workbook=load_workbook(path)
            self.assertEqual(workbook['Вопросы']['B2'].value,'=not a formula')
            self.assertEqual(workbook['Вопросы']['B2'].data_type,'s')
            self.assertEqual(workbook['Материалы плана']['C2'].value,1)
            with self.assertRaises(FileExistsError):
                write_review_workbook(path,review)

    def test_review_preserves_unbound_evidence_without_fabricating_raw_rows(self):
        from ai36_pdf.completion import write_review_workbook
        from openpyxl import load_workbook
        component={'source_page':26,'unbound_reason':'not_allocated',
                   'source_text':'Общая стойка СВ-95-3; распределение не доказано'}
        review={'questions':[],'rows':[],'plan_bound_materials':[],
                'cell_coverage':[],'unbound_materials':[component],
                'question_archive':[{'question':'Старый вопрос','disposition':'replaced',
                                     'reason':'Сужен после сверки источников','evidence_refs':['p26:ocr:1']}]}
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'review.xlsx'
            write_review_workbook(path,review)
            book=load_workbook(path)
            self.assertIn('СВ-95-3',str(book['Общие спецификации']['C2'].value))
            self.assertIn('не реконструированная строка',str(book['Общие спецификации']['D2'].value))
            self.assertEqual(book['Архив вопросов']['A2'].value,'Старый вопрос')
            coverage={row[0]:row for row in book['Покрытие разделов'].iter_rows(min_row=2,values_only=True)}
            self.assertEqual(coverage['Материалы плана'][1],0)
            self.assertIn('не доказаны',coverage['Материалы плана'][2])
            self.assertGreater(book['Материалы плана'].max_row,1)
        self.assertNotIn('raw_rows',component)

    def test_real_full_ocr_produces_safe_rows_and_retains_customer_questions(self):
        from ai36_pdf.completion import prepare_completion
        from ai36_pdf.metadata import load_project_metadata
        from ai36_pdf.mapping import map_structured_facts
        from ai36_pdf.validation import require_valid
        root=Path(__file__).resolve().parents[1]
        source=root/'artifacts/aisks/havan/full_ocr/extracted_document.json'
        if not source.exists():
            self.skipTest('local full-OCR fixture not available')
        extracted=json.loads(source.read_text())
        profile=json.loads((root/'artifacts/templates/canonical_template_profile.v5.json').read_text())
        metadata=load_project_metadata(root/'artifacts/aisks/havan/project_metadata.json',expected_document_sha256=extracted['document']['sha256'])
        facts, bindings, report=prepare_completion(extracted,metadata,profile,sheet='ВЛ-0,4кВ')
        require_valid('structured_facts',facts)
        mapped=map_structured_facts(facts,profile,bindings=bindings['bindings'],row_entities=bindings['row_entities'])
        cells={item['cell']:item['value'] for item in mapped['writes']}
        self.assertEqual(cells['E4'],'ТЭ.СК.262.КС.453002289')
        self.assertEqual(cells['P8'],'СИП-4 4х16')
        self.assertEqual(float(cells['AB8']),0.04)
        self.assertEqual(float(cells['AC8']),0.04)
        self.assertEqual(cells['P6'],'П11')
        self.assertEqual(cells['P7'],'П11')
        self.assertEqual(cells['T6'],'1')
        self.assertEqual(cells['T7'],'1')
        self.assertNotIn('O6',cells)  # no 1->79 crosswalk
        self.assertNotIn('O7',cells)  # no 2->80 crosswalk
        for col in ['R','S','Y','Z']:
            for row in [5,6,7,8]:
                self.assertNotIn(f'{col}{row}',cells)
        # Source-bound visual review resolves the OCR I to II; page 14 corroborates.
        self.assertEqual(cells['L4'], '2')
        self.assertNotIn('V7', cells)  # endpoint narrative still conflicts with the plan legend
        self.assertGreaterEqual(len(cells),25)
        self.assertTrue(report['questions'])
        material_pairs={(item['entity_id'],item['mark'],item['quantity']) for item in report['plan_bound_materials']}
        self.assertIn(('support:plan:1','ES1500',1),material_pairs)
        self.assertIn(('support:plan:2','PA25',1),material_pairs)
        self.assertIn(('support:existing:78','PA25',1),material_pairs)
        self.assertFalse(any(x['code']=='FIELD_TARGET_POLICY_MISSING' for x in mapped['review_issues']))

    def test_table_values_need_units_and_quantity_alignment(self):
        from ai36_pdf.completion import table_quantity
        def block(text,box): return {'text':text,'bbox_px':box}
        blocks=[block('Подвес провода СИП-4 4х16',[10,10,180,30]),block('м',[200,10,220,30]),block('40',[250,10,280,30]),block('99',[250,90,280,110])]
        value=table_quantity(blocks,0)
        self.assertEqual(value[0],'40')
        self.assertIsNone(table_quantity(blocks[:1]+blocks[2:],0))


if __name__=='__main__':
    unittest.main()
