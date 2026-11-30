import json
import tempfile
import unittest
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font

from ai36_pdf.mapping import map_structured_facts
from ai36_pdf.template import TemplateWriteError, derive_blank_template, export_workbook


class MappingRegressionTests(unittest.TestCase):
    def setUp(self):
        self.structured = {
            'facts': [{'fact_id': 'wire', 'field_key': 'conductor.mark',
                       'entity_id': 'line:1', 'status': 'present',
                       'normalized_value': 'СИП-3', 'provenance': [{'page': 1}]}],
            'review_issues': [],
        }
        self.profile = {'sheets': {'S': {
            'allowed_write_cells': ['A4'],
            'header_paths': {'A': 'Провод / Марка'},
        }}}
        self.binding = {'fact_id': 'wire', 'entity_id': 'line:1', 'sheet': 'S',
                        'cell': 'A4', 'row': 4, 'semantic_header_path': 'Провод / Марка'}

    def test_wire_mark_cannot_target_another_material_category(self):
        for header in ('Опора / Марка стойки', 'Траверсы / Марка', 'Изолятор / Марка'):
            with self.subTest(header=header):
                self.profile['sheets']['S']['header_paths']['A'] = header
                binding = {**self.binding, 'semantic_header_path': header}
                result = map_structured_facts(self.structured, self.profile, bindings=[binding])
                self.assertEqual(result['writes'], [])
                self.assertIn('TARGET_HEADER_MISMATCH', {i['code'] for i in result['review_issues']})

    def test_line_name_cannot_target_project_title(self):
        self.structured["facts"][0]["field_key"] = "project.line_name"
        self.profile["sheets"]["S"]["header_paths"]["A"] = "Наименование проекта"
        binding = {**self.binding, "semantic_header_path": "Наименование проекта"}
        result = map_structured_facts(self.structured, self.profile, bindings=[binding])
        self.assertEqual(result["writes"], [])
        self.assertIn("TARGET_HEADER_MISMATCH", {i["code"] for i in result["review_issues"]})

    def test_real_coordinate_headers_keep_the_explicit_axis_binding(self):
        root = Path(__file__).resolve().parents[1]
        profile = json.loads((root / "artifacts/templates/canonical_template_profile.v5.json").read_text())
        self.structured["document"] = {"sha256": "a" * 64}
        self.structured["project_metadata"] = {
            "source_system": "AIS_KS", "source_record_id": "record-1",
            "object_id": "object-1", "pd_id": "pd-1",
            "source_document_sha256": "a" * 64, "source_metadata_sha256": "b" * 64,
            "coordinates": {"crs": "WGS-84", "axis_order": "XY", "zone": None},
        }
        for sheet in ("ВЛ-0,4кВ", "ВЛ-6-10кВ"):
            for field_key, column in (("geometry.source_x", "R"), ("geometry.source_y", "S")):
                with self.subTest(sheet=sheet, field=field_key):
                    fact = self.structured["facts"][0]
                    fact.update(field_key=field_key, entity_id="support:108", normalized_value="335573.2794")
                    header = profile["sheets"][sheet]["header_paths"][column]
                    binding = {**self.binding, "entity_id": "support:108", "sheet": sheet,
                               "cell": f"{column}5", "row": 5, "row_role": "support",
                               "semantic_header_path": header}
                    mapped = map_structured_facts(self.structured, profile, bindings=[binding],
                                                  row_entities={sheet: {"5": "support:108"}})
                    self.assertEqual(len(mapped["writes"]), 1)
                    other = "S" if column == "R" else "R"
                    wrong = {**binding, "cell": f"{other}5",
                             "semantic_header_path": profile["sheets"][sheet]["header_paths"][other]}
                    self.assertEqual(map_structured_facts(
                        self.structured, profile, bindings=[wrong],
                        row_entities={sheet: {"5": "support:108"}},
                    )["writes"], [])

    def test_old_facts_cannot_skip_current_customer_gate(self):
        self.structured["document"] = {
            "sha256": "161c0310679bc018945aa070d5f794c8161ffca4011c341acea76dadcc808594",
        }
        self.structured["facts"][0].update(
            field_key="support.type", entity_id="support:108", provenance=[{"page": 24}],
        )
        self.profile["sheets"]["S"]["header_paths"]["A"] = "Опора / Тип опоры"
        binding = {**self.binding, "entity_id": "support:108", "row_role": "support",
                   "semantic_header_path": "Опора / Тип опоры"}
        for context in (None, []):
            with self.subTest(context=context):
                if context is not None:
                    self.structured["applied_customer_decisions"] = context
                result = map_structured_facts(self.structured, self.profile, bindings=[binding],
                                              row_entities={"S": {"4": "support:108"}})
                self.assertEqual(result["writes"], [])
                self.assertIn("CUSTOMER_DECISION_OPEN_GATE", {i["code"] for i in result["review_issues"]})

    def test_conflicting_targets_are_blank_in_either_order(self):
        self.structured['facts'].append({**self.structured['facts'][0],
                                         'fact_id': 'other', 'normalized_value': 'СИП-4'})
        bindings = [self.binding, {**self.binding, 'fact_id': 'other'}]
        for ordered in (bindings, list(reversed(bindings))):
            result = map_structured_facts(self.structured, self.profile, bindings=ordered)
            self.assertEqual(result['writes'], [])
            self.assertEqual(result['mapping_trace'], [])
            self.assertIn('DUPLICATE_TARGET_CELL', {i['code'] for i in result['review_issues']})


class WorkbookRegressionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.source, self.blank, self.output = [root / n for n in ('source.xlsx', 'blank.xlsx', 'out.xlsx')]
        workbook = Workbook()
        sheet = workbook.active
        assert sheet is not None
        sheet.title = 'S'
        sheet['A1'] = 'Провод'
        sheet['A2'] = 'Марка'
        sheet['A4'] = 'old'
        sheet['A4'].font = Font(name='Calibri')
        workbook.save(self.source)
        workbook.close()
        self.profile = derive_blank_template(self.source, self.blank)

    def test_blank_derivation_rejects_existing_destination(self):
        before = self.blank.read_bytes()
        with self.assertRaises(TemplateWriteError):
            derive_blank_template(self.source, self.blank)
        self.assertEqual(self.blank.read_bytes(), before)

    def test_export_rejects_duplicate_writes_before_creating_output(self):
        with self.assertRaises(TemplateWriteError):
            export_workbook(self.blank, self.output, self.profile, writes=[
                {"sheet": "S", "cell": "A4", "value": "first"},
                {"sheet": "S", "cell": "A4", "value": "second"},
            ])
        self.assertFalse(self.output.exists())

    def test_export_cannot_overwrite_blank(self):
        before = self.blank.read_bytes()
        with self.assertRaises(TemplateWriteError):
            export_workbook(self.blank, self.blank, self.profile,
                            writes=[{'sheet': 'S', 'cell': 'A4', 'value': 'new'}])
        self.assertEqual(self.blank.read_bytes(), before)

    def test_unsupported_excel_values_do_not_produce_successful_output(self):
        for index, (value, field) in enumerate((("x" * 32768, "conductor.mark"),
                                                ("1e9999", "project.voltage_level_kv"),
                                                ("1e-9999", "project.voltage_level_kv"))):
            output = self.output.with_name(f"unsupported-{index}.xlsx")
            with self.subTest(field=field, length=len(value)):
                with self.assertRaises(TemplateWriteError):
                    export_workbook(self.blank, output, self.profile, writes=[
                        {"sheet": "S", "cell": "A4", "field_key": field, "value": value},
                    ])
                self.assertFalse(output.exists())

    def test_strings_are_saved_as_text_not_formulas(self):
        export_workbook(self.blank, self.output, self.profile,
                        writes=[{'sheet': 'S', 'cell': 'A4', 'value': '=1+1'}])
        workbook = load_workbook(self.output, data_only=False)
        self.addCleanup(workbook.close)
        self.assertEqual(workbook['S']['A4'].value, '=1+1')
        self.assertEqual(workbook['S']['A4'].data_type, 's')

    def test_export_rejects_existing_destination_without_modifying_it(self):
        self.output.write_bytes(b'keep')
        with self.assertRaises(TemplateWriteError):
            export_workbook(self.blank, self.output, self.profile, writes=[])
        self.assertEqual(self.output.read_bytes(), b'keep')
