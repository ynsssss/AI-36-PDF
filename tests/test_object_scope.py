import tempfile
import unittest
from pathlib import Path

from openpyxl import Workbook

from ai36_pdf.catalogs import classify_object_scope


def write_types_workbook(path: Path, rows) -> None:
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["Наименование", "Краткое наименование", "Вид объекта",
                  "С установкой КТП", "Тип ИП", "Признак актуальности"])
    for row in rows:
        sheet.append(list(row))
    workbook.save(path)
    workbook.close()


def write_groups_workbook(path: Path, names) -> None:
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["Наименование"])
    for name in names:
        sheet.append([name])
    workbook.save(path)
    workbook.close()


class ClassifyObjectScopeTests(unittest.TestCase):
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

    def _classify(self, value, **kwargs):
        return classify_object_scope(value, self.types_path, self.groups_path, **kwargs)

    def test_confirmed_type_yields_view_and_traceable_catalog_reference(self):
        result = self._classify("Реконструкция ВЛ 0,4-10 кВ")
        self.assertEqual(result.status, "confirmed")
        self.assertEqual(result.object_type, "Реконструкция ВЛ 0,4-10 кВ")
        self.assertEqual(result.object_view, "КР (реконструкция)")
        self.assertEqual(result.object_short_name, "ВЛ")
        self.assertEqual(list(result.issues), [])
        self.assertEqual(len(result.object_type_catalog_sha256), 64)
        self.assertEqual(len(result.voltage_group_catalog_sha256), 64)

    def test_object_type_alone_does_not_raise_a_voltage_group_issue(self):
        result = self._classify("Строительство ВЛ 0,4-10 кВ")
        self.assertEqual(result.status, "confirmed")
        self.assertIsNone(result.voltage_group)
        self.assertEqual([issue["code"] for issue in result.issues], [])

    def test_unconfirmed_type_keeps_raw_text_and_stays_review_required(self):
        result = self._classify("КС КЛ 0,4-10 кВ")
        self.assertEqual(result.status, "review_required")
        self.assertEqual(result.object_type, "КС КЛ 0,4-10 кВ")
        self.assertIsNone(result.object_view)
        self.assertIsNone(result.object_short_name)
        self.assertTrue(any(issue["code"] == "OBJECT_TYPE_NOT_IN_CATALOG"
                            for issue in result.issues))

    def test_ambiguous_type_is_never_resolved_to_one_row(self):
        path = self.root / "dupes.xlsx"
        write_types_workbook(path, [
            ("ВЛ 0,4 кВ", "ВЛ", "КС", "Нет", None, "Да"),
            ("ВЛ 0,4 кВ", "ВЛ", "КР (реконструкция)", "Нет", None, "Да"),
        ])
        result = classify_object_scope("ВЛ 0,4 кВ", path, self.groups_path)
        self.assertEqual(result.status, "review_required")
        self.assertIsNone(result.object_view)
        self.assertTrue(any(issue["code"] == "OBJECT_TYPE_AMBIGUOUS"
                            for issue in result.issues))

    def test_voltage_group_is_confirmed_only_when_the_name_is_in_the_catalog(self):
        result = self._classify("Реконструкция ВЛ 0,4-10 кВ", voltage_group="Опоры")
        self.assertEqual(result.voltage_group, "Опоры")
        self.assertEqual([issue["code"] for issue in result.issues], [])
        missing = self._classify("Реконструкция ВЛ 0,4-10 кВ",
                                voltage_group="Объекты 220 кВ и выше")
        self.assertIsNone(missing.voltage_group)
        self.assertEqual(missing.status, "confirmed")
        self.assertTrue(any(issue["code"] == "VOLTAGE_GROUP_NOT_IN_CATALOG"
                            for issue in missing.issues))

    def test_absent_voltage_group_is_not_itself_an_error(self):
        result = self._classify("Реконструкция ВЛ 0,4-10 кВ")
        self.assertIsNone(result.voltage_group)
        self.assertEqual(result.issues, ())

    def test_blank_object_type_is_reported(self):
        blank = self._classify("   ")
        self.assertEqual(blank.status, "review_required")
        self.assertIsNone(blank.object_type)
        self.assertTrue(any(issue["code"] == "OBJECT_TYPE_EMPTY" for issue in blank.issues))

    def test_catalog_problems_are_reported_not_swallowed(self):
        for types_path, groups_path in (
            (self.root / "absent.xlsx", self.groups_path),
            (self.types_path, self.root / "absent.xlsx"),
        ):
            with self.subTest(types_path=types_path), self.assertRaises(FileNotFoundError):
                classify_object_scope("Реконструкция ВЛ 0,4-10 кВ", types_path, groups_path)

    def test_serialized_scope_keeps_raw_text_and_issue_codes(self):
        payload = self._classify("КС КЛ 0,4-10 кВ").to_dict()
        self.assertEqual(payload["raw_value"], "КС КЛ 0,4-10 кВ")
        self.assertEqual(payload["object_type"], "КС КЛ 0,4-10 кВ")
        self.assertIsNone(payload["object_view"])
        self.assertIn("OBJECT_TYPE_NOT_IN_CATALOG",
                      [issue["code"] for issue in payload["issues"]])


if __name__ == '__main__':
    unittest.main()
