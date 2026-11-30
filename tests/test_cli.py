import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pymupdf
from openpyxl import load_workbook

from ai36_pdf.cli import main


def make_cli_pdf(path: Path) -> None:
    document = pymupdf.open()
    page = document.new_page(width=400, height=300)
    page.insert_text(
        (30, 70),
        "TEP: route length = 43 m; SIP-3 3x(1x70), support #108",
        fontsize=14,
    )
    document.save(path)
    document.close()


def make_extracted_header_fixture(path: Path) -> None:
    extracted = {
        "schema_version": "1.0",
        "document": {"path": "fixture.pdf", "sha256": "c" * 64, "page_count": 2},
        "pages": [
            {
                "page": 1,
                "native_text": {
                    "status": "usable",
                    "text": (
                        "Задание на проектирование\nДоговор ТП №2026/ПрЭС/26253/Т88\n"
                        "уровень напряжения 10 кВ\nПС 35 Нижний Услон"
                    ),
                    "engine": "PyMuPDF",
                },
            },
            {
                "page": 2,
                "ocr": {
                    "status": "success", "engine": "PaddleOCR", "config": {"limit": 640},
                    "blocks": [
                        {"text": "Центр питания", "bbox_px": [100, 100, 220, 120], "score": 0.94},
                        {"text": "ПС 35 Нижний Услон", "bbox_px": [500, 101, 680, 121], "score": 0.93},
                        {"text": "Уробень напряжения кВ", "bbox_px": [100, 150, 250, 170], "score": 0.97},
                        {"text": "10 kB", "bbox_px": [500, 151, 560, 171], "score": 0.83},
                    ],
                },
            },
        ],
        "fact_groups": [],
        "review_issues": [],
    }
    path.write_text(json.dumps(extracted, ensure_ascii=False), encoding="utf-8")


class CLITests(unittest.TestCase):
    def test_extract_passes_cli_ocr_limit_to_paddle_adapter(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            output = root / "extracted.json"
            extracted_result = {
                "document": {"path": "source.pdf", "sha256": "a" * 64, "page_count": 1},
                "pages": [{"page": 1}],
                "fact_groups": [],
                "review_issues": [],
                "schema_version": "1.0",
            }
            with (
                patch("ai36_pdf.cli.PaddleOCRAdapter") as adapter_class,
                patch("ai36_pdf.cli.extract_pdf", return_value=extracted_result) as extract,
            ):
                main(
                    [
                        "extract",
                        "source.pdf",
                        "--ocr",
                        "paddle",
                        "--limit",
                        "768",
                        "--output",
                        str(output),
                    ]
                )

            adapter_class.assert_called_once_with(
                config={"text_det_limit_side_len": 768}
            )
            self.assertEqual(
                extract.call_args.kwargs["config"].ocr_config,
                {"text_det_limit_side_len": 768},
            )

    def test_extract_then_resolve_writes_stage_a_and_structured_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pdf = root / "source.pdf"
            extracted = root / "extracted_document.json"
            structured = root / "structured_facts.json"
            make_cli_pdf(pdf)

            self.assertEqual(
                main(
                    [
                        "extract",
                        str(pdf),
                        "--output",
                        str(extracted),
                        "--render-dir",
                        str(root / "renders"),
                    ]
                ),
                0,
            )
            self.assertEqual(
                main(["resolve", str(extracted), "--output", str(structured)]),
                0,
            )

            extracted_data = json.loads(extracted.read_text(encoding="utf-8"))
            structured_data = json.loads(structured.read_text(encoding="utf-8"))
            self.assertEqual(extracted_data["document"]["page_count"], 1)
            self.assertTrue(any(fact["field_key"] == "length.route_km" for fact in structured_data["facts"]))

    def test_resolve_accepts_local_metadata_sidecar_and_keeps_date_unresolved(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pdf = root / "source.pdf"
            extracted = root / "extracted_document.json"
            sidecar = root / "project_metadata.json"
            structured = root / "structured_facts.json"
            make_cli_pdf(pdf)
            self.assertEqual(
                main([
                    "extract", str(pdf), "--output", str(extracted),
                    "--render-dir", str(root / "renders"),
                ]),
                0,
            )
            extracted_data = json.loads(extracted.read_text(encoding="utf-8"))
            metadata = {
                "schema_version": "1.0.0", "source_system": "AIS_KS",
                "source_record_id": "record-42", "retrieved_at": "2026-10-07T12:00:00+03:00",
                "source_document_sha256": extracted_data["document"]["sha256"],
                "object_id": "object-17", "object_code": "OBJ-17", "pd_id": "pd-23",
                "pd_number": "ПД-23", "pd_name": "Проект линии", "file_ids": ["file-1"],
                "coordinates": {"crs": "WGS-84", "axis_order": "XY", "zone": None},
                "oo.plan_comissioning_date": "2026-08-14",
            }
            sidecar.write_text(json.dumps(metadata, ensure_ascii=False), encoding="utf-8")

            self.assertEqual(
                main([
                    "resolve", str(extracted), "--metadata", str(sidecar),
                    "--output", str(structured),
                ]),
                0,
            )
            structured_data = json.loads(structured.read_text(encoding="utf-8"))
            date_fact = next(f for f in structured_data["facts"] if f["field_key"] == "commissioning.date")
            self.assertEqual(date_fact["status"], "unresolved")
            self.assertIsNone(date_fact["provenance"][0]["page"])
            self.assertEqual(structured_data["project_metadata"]["oo.plan_comissioning_date"], "2026-08-14")

    def test_header_evidence_resolves_through_shared_export_mapper(self):
        root_dir = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            extracted = root / "extracted.json"
            structured = root / "structured.json"
            bindings = root / "bindings.json"
            output = root / "filled.xlsx"
            make_extracted_header_fixture(extracted)
            bindings.write_text('{"bindings": []}', encoding="utf-8")

            self.assertEqual(main(["resolve", str(extracted), "--output", str(structured)]), 0)
            resolved = json.loads(structured.read_text(encoding="utf-8"))
            project_facts = {f["field_key"]: f for f in resolved["facts"] if f["field_key"].startswith("project.")}
            self.assertEqual(project_facts["project.title"]["status"], "present")
            self.assertEqual(project_facts["project.supply_point"]["status"], "present")
            self.assertEqual(project_facts["project.voltage_level_kv"]["status"], "present")

            self.assertEqual(
                main([
                    "export", str(structured), "--profile",
                    str(root_dir / "artifacts/templates/canonical_template_profile.v5.json"),
                    "--template", str(root_dir / "artifacts/templates/canonical_blank.v5.xlsx"),
                    "--bindings", str(bindings), "--output", str(output),
                    "--project-header-sheet", "ВЛ-0,4кВ",
                ]),
                0,
            )
            workbook = load_workbook(output, data_only=True)
            try:
                sheet = workbook["ВЛ-0,4кВ"]
                self.assertIsNone(sheet["B4"].value)
                self.assertIsNone(sheet["J4"].value)
                self.assertEqual(sheet["K4"].value, 10)
                self.assertEqual(sheet["K4"].data_type, "n")
            finally:
                workbook.close()
            report_path = output.with_suffix(".validation_report.json")
            report = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertEqual(report["changed_cells"], ["ВЛ-0,4кВ!K4"])
            self.assertEqual(
                sum(issue["code"] == "FIELD_TARGET_POLICY_MISSING" for issue in report["review_issues"]),
                2,
            )
            self.assertEqual(report["applied_customer_decision_ids"],
                             ["customer-answer-1", "customer-answer-3", "customer-answer-4"])
            decisions = resolved["applied_customer_decisions"]
            self.assertEqual(
                {decision["decision_id"] for decision in decisions},
                {"customer-answer-3", "customer-answer-4"},
            )


if __name__ == "__main__":
    unittest.main()
