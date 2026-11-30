import tempfile
import unittest
from pathlib import Path
from openpyxl import Workbook, load_workbook
from ai36_pdf.template import derive_blank_template


class SheetBodyTests(unittest.TestCase):
    def test_different_header_depths_clear_all_foreign_data_without_touching_source(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            source=root/'source.xlsx'
            blank=root/'blank.xlsx'
            book=Workbook()
            line=book.active
            assert line is not None
            line.title='ВЛ'
            line['A1']='Объект'
            line['A2']='Материал'
            line['A3']='марка'
            line['A4']='original line data'
            cable=book.create_sheet('КЛ')
            cable['A1']='Объект'
            cable['A2']='Наименование'
            cable['A3']='foreign project'
            book.save(source)
            before=source.read_bytes()
            profile=derive_blank_template(source,blank,body_start_rows={'КЛ':3})
            result=load_workbook(blank)
            self.assertEqual(result['ВЛ']['A3'].value,'марка')
            self.assertIsNone(result['ВЛ']['A4'].value)
            self.assertEqual(result['КЛ']['A2'].value,'Наименование')
            self.assertIsNone(result['КЛ']['A3'].value)
            self.assertEqual(profile['sheets']['КЛ']['header_rows'],[1,2])
            self.assertEqual(profile['sheets']['ВЛ']['header_rows'],[1,2,3])
            self.assertIn('A3',profile['sheets']['КЛ']['allowed_write_cells'])
            self.assertNotIn('A3',profile['sheets']['ВЛ']['allowed_write_cells'])
            self.assertEqual(source.read_bytes(),before)

    def test_unknown_sheet_override_is_rejected_before_creating_blank(self):
        with tempfile.TemporaryDirectory() as directory:
            source=Path(directory)/'source.xlsx'
            blank=Path(directory)/'blank.xlsx'
            Workbook().save(source)
            with self.assertRaises(ValueError):
                derive_blank_template(source,blank,body_start_rows={'unknown':3})
            self.assertFalse(blank.exists())


if __name__=='__main__':
    unittest.main()
