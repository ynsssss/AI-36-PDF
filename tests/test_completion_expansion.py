"""Evidence-preserving completion expansion, without copying sample values."""
import json
from pathlib import Path
import tempfile
import unittest

from openpyxl import Workbook, load_workbook

from ai36_pdf.project_header import extract_project_header_readings
from ai36_pdf.template import derive_blank_template
from fixture_gate import require


class SupplyChainTests(unittest.TestCase):
    def test_completion_accepts_region_refinement_input(self):
        from ai36_pdf.cli import build_parser
        args = build_parser().parse_args(['complete', 'extracted.json', '--metadata', 'metadata.json',
            '--profile', 'profile.json', '--template', 'blank.xlsx', '--sheet', 'ВЛ-0,4кВ',
            '--output', 'filled.xlsx', '--refine-regions', 'regions.json', '--verify-numeric'])
        self.assertEqual(args.refine_regions, 'regions.json')
        self.assertTrue(args.verify_numeric)

    def test_complete_accepts_saved_llm_suggestions_input(self):
        from ai36_pdf.cli import build_parser
        args = build_parser().parse_args(['complete', 'extracted.json', '--metadata', 'metadata.json',
            '--profile', 'profile.json', '--template', 'blank.xlsx', '--sheet', 'ВЛ-0,4кВ',
            '--output', 'filled.xlsx', '--llm-suggestions', 'suggestions.json'])
        self.assertEqual(args.llm_suggestions, 'suggestions.json')

    def test_assignment_keeps_named_feeder_and_literal_destination(self):
        pages = [{'page': 6, 'text': 'ЗАДАНИЕ НА ПРОЕКТИРОВАНИЕ\n'
                  'ПС 35 Нижний Услон ВЛ 10 кВ №6 Нижний Услон-Завод к проектируемой опоре ВЛ 0.4\n'
                  'кВ Л.2 КТП-601\n8.\nСледующий раздел'}]
        readings = dict(extract_project_header_readings(pages))
        self.assertIn('project.supply_chain', readings)
        chain = readings['project.supply_chain']
        self.assertEqual(chain['value'], 'ПС 35 Нижний Услон ВЛ 10 кВ №6 Нижний Услон-Завод к проектируемой опоре ВЛ 0.4 кВ Л.2 КТП-601')
        self.assertEqual(chain['page'], 6)
        self.assertEqual(chain['method'], 'direct_text')
        self.assertEqual(chain['source_role'], 'assignment')
        self.assertNotIn('Следующий', chain['value'])


class OtherColumnTests(unittest.TestCase):
    def test_cli_accepts_explicit_other_materials_sheet(self):
        from ai36_pdf.cli import build_parser
        args = build_parser().parse_args(['template-profile', 'source.xlsx',
            '--blank', 'blank.xlsx', '--output', 'profile.json',
            '--other-materials-sheet', 'ВЛ-0,4кВ'])
        self.assertEqual(args.other_materials_sheet, ['ВЛ-0,4кВ'])

    def test_opt_in_other_column_preserves_original_headers_and_clears_body(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'source.xlsx'
            blank = Path(directory) / 'blank.xlsx'
            workbook = Workbook()
            sheet = workbook.active
            assert sheet is not None
            sheet.title = 'ВЛ-0,4кВ'
            sheet['A1'] = 'Шапка'
            sheet['B2'] = 'Прежняя колонка'
            sheet['B4'] = 'sample is not evidence'
            workbook.save(source)
            before = source.read_bytes()
            profile = derive_blank_template(source, blank, template_id='other-test',
                                             other_materials_sheets=['ВЛ-0,4кВ'])
            result = load_workbook(blank)
            output_sheet = result['ВЛ-0,4кВ']
            self.assertEqual(output_sheet['A1'].value, 'Шапка')
            self.assertEqual(output_sheet['B2'].value, 'Прежняя колонка')
            self.assertEqual(output_sheet['C1'].value, 'Прочее')
            self.assertEqual(profile['sheets']['ВЛ-0,4кВ']['header_paths']['C'], 'Прочее')
            self.assertIn('C4', profile['sheets']['ВЛ-0,4кВ']['allowed_write_cells'])
            self.assertIsNone(output_sheet['B4'].value)
            self.assertEqual(source.read_bytes(), before)
            result.close()

    def test_unknown_sheet_is_rejected_before_creating_blank(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'source.xlsx'
            blank = Path(directory) / 'blank.xlsx'
            Workbook().save(source)
            with self.assertRaises(ValueError):
                derive_blank_template(source, blank, template_id='other-test',
                                      other_materials_sheets=['missing'])
            self.assertFalse(blank.exists())


class CompletionMaterialTests(unittest.TestCase):
    def test_incomplete_document_cannot_silently_produce_completion(self):
        from ai36_pdf.completion import prepare_completion
        from ai36_pdf.metadata import load_project_metadata
        root = Path(__file__).resolve().parents[1]
        source = root / 'artifacts/aisks/havan/full_ocr/extracted_document.json'
        if not source.exists():
            self.skipTest('real full OCR fixture not available')
        extracted = json.loads(source.read_text())
        page = next(p for p in extracted['pages'] if p.get('ocr', {}).get('status') == 'success')
        page['ocr']['status'] = 'skipped'
        page['ocr']['blocks'] = []
        profile = json.loads((root / 'artifacts/templates/canonical_template_profile.v6.json').read_text())
        metadata = load_project_metadata(root / 'artifacts/aisks/havan/project_metadata.json',
                                         expected_document_sha256=extracted['document']['sha256'])
        with self.assertRaisesRegex(ValueError, 'readable evidence for every page'):
            prepare_completion(extracted, metadata, profile, sheet='ВЛ-0,4кВ')

    def test_reconciled_support_inventory_and_line_header_voltage(self):
        require('artifacts/aisks/havan/pipeline.v5/prepared_document.json')
        from ai36_pdf.completion import prepare_completion
        from ai36_pdf.mapping import map_structured_facts
        from ai36_pdf.metadata import load_project_metadata
        root = Path(__file__).resolve().parents[1]
        extracted = json.loads((root / 'artifacts/aisks/havan/pipeline.v5/prepared_document.json').read_text())
        profile = json.loads((root / 'artifacts/templates/canonical_template_profile.v7.json').read_text())
        metadata = load_project_metadata(root / 'artifacts/aisks/havan/project_metadata.json',
                                         expected_document_sha256=extracted['document']['sha256'])
        facts, binding, _ = prepare_completion(extracted, metadata, profile, sheet='ВЛ-0,4кВ')
        mapped = map_structured_facts(facts, profile, bindings=binding['bindings'], row_entities=binding['row_entities'])
        cells = {w['cell']: w['value'] for w in mapped['writes']}
        self.assertEqual(cells.get('Q6'), 1)
        self.assertEqual(cells.get('Q7'), 1)
        self.assertEqual(str(cells.get('AA4')), '0.4')
        for cell in ('Q5', 'AA5', 'AA6', 'AA7', 'X6', 'X7'):
            self.assertNotIn(cell, cells)
        count = next(f for f in facts['facts'] if f['field_key']=='support.object_count')
        self.assertEqual({p['page'] for p in count['provenance']}, {29, 30, 31})

    def test_plan_bound_unclassified_items_go_only_to_matching_other_rows(self):
        from ai36_pdf.completion import prepare_completion
        from ai36_pdf.mapping import map_structured_facts
        from ai36_pdf.metadata import load_project_metadata
        root = Path(__file__).resolve().parents[1]
        source = root / 'artifacts/aisks/havan/full_ocr/extracted_document.json'
        if not source.exists():
            self.skipTest('real full OCR fixture not available')
        extracted = json.loads(source.read_text())
        profile = json.loads((root / 'artifacts/templates/canonical_template_profile.v6.json').read_text())
        sheet = profile['sheets']['ВЛ-0,4кВ']
        sheet['header_paths']['AV'] = 'Прочее'
        sheet['allowed_write_cells'].extend(f'AV{r}' for r in range(4, 9))
        metadata = load_project_metadata(root / 'artifacts/aisks/havan/project_metadata.json',
                                         expected_document_sha256=extracted['document']['sha256'])
        facts, binding, report = prepare_completion(extracted, metadata, profile, sheet='ВЛ-0,4кВ')
        mapped = map_structured_facts(facts, profile, bindings=binding['bindings'],
                                      row_entities=binding['row_entities'])
        cells = {item['cell']: item['value'] for item in mapped['writes']}
        self.assertEqual(cells.get('A4'), 1)
        self.assertIn('J4', cells)
        self.assertIn('Нижний Услон-Завод', cells['J4'])
        self.assertEqual(cells.get('I5'), 'опора (сущест)')
        for row in range(5, 9):
            self.assertEqual(cells.get(f'AU{row}'), '2')
            self.assertEqual(cells.get(f'AT{row}'), '2')  # visually corrected, project provenance retained
        for row, mark in [(5, 'PA25'), (6, 'ES1500'), (7, 'PA25')]:
            self.assertIn(f'AV{row}', cells)
            payload = json.loads(cells[f'AV{row}'])
            self.assertEqual(payload['schema_version'], '1.0.0')
            self.assertEqual(payload['items'][0]['mark_raw'], mark)
            self.assertEqual(payload['items'][0]['quantity'], 1)
            self.assertIsNone(payload['items'][0]['category'])
            self.assertIn(29, payload['items'][0]['source_pages'])
            if row == 7:
                cabinet = next(i for i in payload['items'] if i.get('item_kind') == 'narrative_equipment')
                self.assertIn('НКУ-ЩУ-3-4', cabinet['mark_raw'])
                self.assertEqual(cabinet['quantity'], 1)
                self.assertEqual(cabinet['unit'], 'шт')
                self.assertEqual(cabinet['source_pages'], [13, 28])
        self.assertNotIn('AV4', cells)
        self.assertNotIn('AV8', cells)
        self.assertIn('engineering_items', report)
        self.assertTrue(report.get('logical_engineering_rows'))
        self.assertTrue(all('quantity_evidence' in r for r in report['logical_engineering_rows']))
        self.assertTrue(report['engineering_items'])
        self.assertTrue(any(i['item_kind'] == 'coordinate_pair' for i in report['engineering_items']))
        self.assertTrue(any(i['code'] == 'conflicting_quantity' for i in report['engineering_issues']))
        self.assertFalse(any(e['code'] == 'FIELD_TARGET_POLICY_MISSING' for e in mapped['review_issues']))


if __name__ == '__main__':
    unittest.main()
