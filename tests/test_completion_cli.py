import unittest
import contextlib
import io
import json
from pathlib import Path
import tempfile
from openpyxl import load_workbook
from ai36_pdf.cli import build_parser, main


class CompletionCLITests(unittest.TestCase):
    def test_clean_template_export_and_rejection_of_old_mixed_header_template(self):
        root=Path(__file__).resolve().parents[1]
        extracted=root/'artifacts/aisks/havan/full_ocr/extracted_document.json'
        if not extracted.exists() or not (root/'artifacts/templates/canonical_template_profile.v6.json').exists():
            self.skipTest('local Havan completion fixture unavailable')
        with tempfile.TemporaryDirectory() as directory:
            target=Path(directory)/'filled.xlsx'
            def args(version):
                return ['complete',str(extracted),'--metadata',str(root/'artifacts/aisks/havan/project_metadata.json'),
                    '--profile',str(root/f'artifacts/templates/canonical_template_profile.v{version}.json'),
                    '--template',str(root/f'artifacts/templates/canonical_blank.v{version}.xlsx'),
                    '--sheet','ВЛ-0,4кВ','--output',str(target)]
            with self.assertRaisesRegex(ValueError,'КЛ data must start at row 3'):
                main(args(5))
            self.assertFalse(target.exists())
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(main(args(6)),0)
            workbook=load_workbook(target)
            profile=json.loads((root/'artifacts/templates/canonical_template_profile.v6.json').read_text())
            for sheet in workbook:
                if sheet.title=='ВЛ-0,4кВ':
                    continue
                first=profile['sheets'][sheet.title]['body_start_row']
                self.assertFalse(any(cell.value is not None for row in sheet.iter_rows(min_row=first) for cell in row))
            self.assertTrue(target.with_suffix('.review.xlsx').exists())
            validation=json.loads(target.with_suffix('.validation_report.json').read_text())
            self.assertEqual(validation['template_integrity'],'passed')
            self.assertEqual(validation['unexpected_changed_cells'],[])
            with self.assertRaises(ValueError):
                main(args(6))

    def test_command_requires_explicit_sheet_metadata_and_registered_template(self):
        args=build_parser().parse_args(['complete','source.json','--metadata','metadata.json',
            '--profile','profile.json','--template','blank.xlsx','--sheet','ВЛ-0,4кВ','--output','filled.xlsx'])
        self.assertEqual(args.sheet,'ВЛ-0,4кВ')
        self.assertEqual(args.input,'source.json')


if __name__=='__main__':
    unittest.main()
