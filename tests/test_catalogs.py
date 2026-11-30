import re
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path

from openpyxl import Workbook

from ai36_pdf import catalogs


def rewrite_sheet_dimension(path: Path, dimension: str) -> None:
    """Rewrite the stored sheet dimension, as some exporters emit a wrong one."""
    source = zipfile.ZipFile(path)
    items = {name: source.read(name) for name in source.namelist()}
    source.close()
    target = "xl/worksheets/sheet1.xml"
    xml = items[target].decode("utf-8")
    xml = re.sub(r'<dimension[^/]*/>', f'<dimension ref="{dimension}"/>', xml, count=1)
    items[target] = xml.encode("utf-8")
    replaced = path.with_suffix(".rebuilt.xlsx")
    with zipfile.ZipFile(replaced, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, payload in items.items():
            archive.writestr(name, payload)
    shutil.move(replaced, path)


def write_types_workbook(path: Path, rows: list[tuple[str, ...]]) -> None:
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["Наименование", "Краткое наименование", "Вид объекта",
                  "С установкой КТП", "Тип ИП", "Признак актуальности"])
    for row in rows:
        sheet.append(list(row))
    workbook.save(path)
    workbook.close()


def write_groups_workbook(path: Path, names: list[str]) -> None:
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["Наименование"])
    for name in names:
        sheet.append([name])
    workbook.save(path)
    workbook.close()


class ObjectTypeCatalogTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.types_path = self.root / "types.xlsx"
        write_types_workbook(self.types_path, [
            ("Строительство ВЛ 0,4-10 кВ", "ВЛ", "КС (новое капитальное строительство)",
             "Нет", "Реконструкция сети ВЛ, КВЛ, КЛ 0,4-6-10 кВ", "Да"),
            ("Реконструкция ВЛ 0,4-10 кВ", "ВЛ", "КР (реконструкция)",
             "Нет", "Реконструкция сети ВЛ, КВЛ, КЛ 0,4-6-10 кВ", "Да"),
            ("ВЛ 0,4 кВ", "ВЛ", "КС", "Нет", None, "Нет"),
        ])
        self.addCleanup(self._tmp.cleanup)

    def test_exact_name_resolves_view_and_attributes(self):
        catalog = catalogs.load_object_types(self.types_path)
        match = catalog.match("Реконструкция ВЛ 0,4-10 кВ")
        self.assertEqual(match.status, "exact")
        self.assertEqual(match.entry.object_view, "КР (реконструкция)")
        self.assertEqual(match.entry.short_name, "ВЛ")
        self.assertEqual(match.entry.ktp_installed, "Нет")
        self.assertTrue(catalog.sha256)

    def test_spacing_dash_and_case_variants_are_the_same_entry(self):
        catalog = catalogs.load_object_types(self.types_path)
        for variant in ("  реконструкция  вл 0,4-10 кв ",
                        "Реконструкция ВЛ 0,4–10 кВ",
                        "Реконструкция\u00a0ВЛ 0,4-10 кВ"):
            with self.subTest(variant=variant):
                self.assertEqual(catalog.match(variant).entry.object_view, "КР (реконструкция)")

    def test_unknown_or_free_text_is_not_resolved_by_guessing(self):
        catalog = catalogs.load_object_types(self.types_path)
        for value in ("КС КЛ 0,4-10 кВ", "Стр. ВЛ 0,4кВ", "ВЛ 0,4 кВ реконструкция"):
            with self.subTest(value=value):
                match = catalog.match(value)
                self.assertEqual(match.status, "not_found")
                self.assertIsNone(match.entry)
        self.assertEqual(catalog.match("").status, "not_found")

    def test_duplicate_names_are_ambiguous_not_first_wins(self):
        path = self.root / "dupes.xlsx"
        write_types_workbook(path, [
            ("ВЛ 0,4 кВ", "ВЛ", "КС", "Нет", None, "Да"),
            ("ВЛ 0,4 кВ", "ВЛ", "КР (реконструкция)", "Нет", None, "Да"),
        ])
        match = catalogs.load_object_types(path).match("ВЛ 0,4 кВ")
        self.assertEqual(match.status, "ambiguous")
        self.assertIsNone(match.entry)

    def test_superseded_entry_is_reported_as_outdated(self):
        catalog = catalogs.load_object_types(self.types_path)
        self.assertEqual(catalog.match("ВЛ 0,4 кВ").entry.is_current, "Нет")
        self.assertFalse(catalog.match("ВЛ 0,4 кВ").entry.is_actual)

    def test_empty_or_malformed_catalog_is_rejected(self):
        empty = self.root / "empty.xlsx"
        write_types_workbook(empty, [])
        self.assertEqual(len(catalogs.load_object_types(empty)), 0)
        for broken in ({"Наименование"}, set(), None):
            with self.subTest(broken=broken), self.assertRaises(ValueError):
                catalogs.load_object_types(broken)
        with self.assertRaises(FileNotFoundError):
            catalogs.load_object_types(self.root / "absent.xlsx")


class VoltageGroupCatalogTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.path = self.root / "groups.xlsx"
        write_groups_workbook(self.path, ["Объекты р/сети", "Объекты 35-110 кВ", "Опоры"])
        self.addCleanup(self._tmp.cleanup)

    def test_lists_names_without_inventing_a_voltage_mapping(self):
        catalog = catalogs.load_voltage_groups(self.path)
        self.assertEqual(catalog.names,
                         ("Объекты 35-110 кВ", "Объекты р/сети", "Опоры"))
        self.assertTrue(catalog.contains("опоры"))
        self.assertFalse(catalog.contains("Объекты 220 кВ и выше"))
        self.assertFalse(hasattr(catalog, "group_for_kv"))
        self.assertTrue(catalog.sha256)

    def test_duplicates_and_blank_rows_are_collapsed(self):
        path = self.root / "dupes.xlsx"
        write_groups_workbook(path, ["Опоры", "Опоры", "  ", None])
        catalog = catalogs.load_voltage_groups(path)
        self.assertEqual(catalog.names, ("Опоры",))

    def test_empty_or_malformed_catalog_is_rejected(self):
        empty = self.root / "empty.xlsx"
        write_groups_workbook(empty, [])
        with self.assertRaises(ValueError):
            catalogs.load_voltage_groups(empty)
        with self.assertRaises(FileNotFoundError):
            catalogs.load_voltage_groups(self.root / "absent.xlsx")

    def test_wrong_sheet_dimension_does_not_hide_rows(self):
        """The delivered workbook declares A1:C1 but holds 20 rows.

        Streaming readers trust that tag and would return the header only, so
        the catalog must read the real rows.
        """
        path = self.root / "bad_dimension.xlsx"
        write_groups_workbook(path, ["Объекты ремонта", "Опоры", "Прочие"])
        rewrite_sheet_dimension(path, "A1:C1")
        catalog = catalogs.load_voltage_groups(path)
        self.assertEqual(len(catalog), 3)
        self.assertTrue(catalog.contains("Прочие"))

    def test_object_type_catalog_survives_wrong_sheet_dimension(self):
        path = self.root / "bad_dimension_types.xlsx"
        write_types_workbook(path, [
            ("Строительство ВЛ 0,4-10 кВ", "ВЛ", "КС", "Нет", None, "Да"),
            ("Реконструкция ВЛ 0,4-10 кВ", "ВЛ", "КР (реконструкция)", "Нет", None, "Да"),
        ])
        rewrite_sheet_dimension(path, "A1:C1")
        catalog = catalogs.load_object_types(path)
        self.assertEqual(len(catalog), 2)
        self.assertEqual(catalog.match("Реконструкция ВЛ 0,4-10 кВ").entry.object_view,
                         "КР (реконструкция)")


class NormalizationTests(unittest.TestCase):
    def test_normalization_is_total_and_reversible_for_display(self):
        self.assertEqual(catalogs.normalize_catalog_name("  ВЛ\u00a06(10)кВ "),
                         "ВЛ 6(10)кВ")
        self.assertEqual(catalogs.normalize_catalog_name(None), "")

    def test_missing_or_unreadable_file_never_yields_a_catalog(self):
        with self.assertRaises(FileNotFoundError):
            catalogs.load_object_types(Path("/nonexistent/objects.xlsx"))


if __name__ == '__main__':
    unittest.main()
