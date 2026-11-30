import json
import tempfile
import unittest
from pathlib import Path

from openpyxl import Workbook
from openpyxl.worksheet.worksheet import Worksheet

from ai36_pdf.cli import main


def write_types_workbook(path: Path, rows) -> None:
    workbook = Workbook()
    sheet: Worksheet = workbook.active
    sheet.append(["Наименование", "Краткое наименование", "Вид объекта",
                  "С установкой КТП", "Тип ИП", "Признак актуальности"])
    for row in rows:
        sheet.append(list(row))
    workbook.save(path)
    workbook.close()


def write_groups_workbook(path: Path, names) -> None:
    workbook = Workbook()
    sheet: Worksheet = workbook.active
    sheet.append(["Наименование"])
    for name in names:
        sheet.append([name])
    workbook.save(path)
    workbook.close()


class ScopeCommandTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.types_path = self.root / "types.xlsx"
        self.groups_path = self.root / "groups.xlsx"
        write_types_workbook(self.types_path, [
            ("Строительство ВЛ 0,4-10 кВ", "ВЛ", "КС (новое капитальное строительство)",
             "Нет", "Реконструкция сети ВЛ, КВЛ, КЛ 0,4-6-10 кВ", "Да"),
            ("Реконструкция ВЛ 0,4-10 кВ", "ВЛ", "КР (реконструкция)",
             "Нет", "Реконструкция сети ВЛ, КВЛ, КЛ 0,4-6-10 кВ", "Да"),
        ])
        write_groups_workbook(self.groups_path, ["Объекты р/сети", "Опоры"])
        self.addCleanup(self._tmp.cleanup)

    def test_scope_command_writes_status_view_and_raw_value(self):
        tmp = self._tmp.name
        if True:
            output = Path(tmp) / "scope.json"
            code = main([
                "scope",
                "--object-types", str(self.types_path),
                "--voltage-groups", str(self.groups_path),
                "--object-type", "Реконструкция ВЛ 0,4-10 кВ",
                "--voltage-group", "Опоры",
                "--output", str(output),
            ])
            self.assertEqual(code, 0)
            payload = json.loads(output.read_text("utf-8"))
        self.assertEqual(payload["object_scope"]["status"], "confirmed")
        self.assertEqual(payload["object_scope"]["object_view"], "КР (реконструкция)")
        self.assertEqual(payload["object_scope"]["voltage_group"], "Опоры")
        self.assertEqual(len(payload["object_scope"]["object_type_catalog_sha256"]), 64)

    def test_unknown_object_type_is_reported_and_not_silently_resolved(self):
        tmp = self._tmp.name
        if True:
            output = Path(tmp) / "scope.json"
            code = main([
                "scope",
                "--object-types", str(self.types_path),
                "--object-type", "КС КЛ 0,4-10 кВ",
                "--output", str(output),
            ])
            self.assertEqual(code, 0)
            payload = json.loads(output.read_text("utf-8"))
        self.assertEqual(payload["object_scope"]["status"], "review_required")
        self.assertIsNone(payload["object_scope"]["object_view"])
        self.assertEqual(payload["object_scope"]["object_type"], "КС КЛ 0,4-10 кВ")

    def test_missing_required_object_type_is_rejected(self):
        tmp = self._tmp.name
        if True:
            output = Path(tmp) / "scope.json"
            with self.assertRaises(SystemExit):
                main([
                    "scope",
                    "--object-types", str(self.types_path),
                    "--output", str(output),
                ])

    def test_missing_catalog_is_rejected_before_writing(self):
        tmp = self._tmp.name
        if True:
            output = Path(tmp) / "scope.json"
            with self.assertRaises(FileNotFoundError):
                main([
                    "scope",
                    "--object-types", str(self.root / "absent.xlsx"),
                    "--object-type", "Опоры",
                    "--output", str(output),
                ])
            self.assertFalse(output.exists())


if __name__ == '__main__':
    unittest.main()
