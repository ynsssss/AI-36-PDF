"""Produce the example run bundles the viewer needs, including a fresh OCR run.

The viewer works from the two bundles produced here, never from the cached
extraction committed under `example/ocr/` (that file belongs to the documented
offline example in the top-level README).

    output/runs/fresh-ocr/   Tesseract 5 actually run on the non-usable pages
    output/runs/no-ocr/      native text layer only, OCR deliberately absent

Each bundle contains prepared / evidence / routes / facts JSON, the same shapes
the step chain produces, so build.py treats all three runs identically.

Note: this calls pipeline internals (`project_run._pages` and friends) on
purpose. It is a dev tool for producing inspection material, not a pipeline
stage; it never writes into a finished run directory.

Usage:
    python tools/viewer/make_runs.py            # build both, reuse cached OCR
    python tools/viewer/make_runs.py --force    # re-run Tesseract
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from ai36_pdf.pdf_extract import PDFExtractConfig, extract_pdf
from ai36_pdf.project_cable_journal import native_journal
from ai36_pdf.project_climate_table import numbered_climate_tables
from ai36_pdf.project_document_facts import extract_project_facts
from ai36_pdf.project_ocr import ProjectTesseract
from ai36_pdf.project_routes import discover, evidence_index
from ai36_pdf.project_run import _apparatus_ledger, _material_rows, _pages
from ai36_pdf.work_grid import verified_work_rows

PDF = Path("example/input/source.pdf")
OUT = Path("output/runs")

DPI = 150
MAX_PIXELS = 20_000_000


def dump(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as stream:
        json.dump(payload, stream, ensure_ascii=False, indent=1)


def extract(name: str, *, with_ocr: bool, force: bool) -> tuple[dict, float]:
    target = OUT / name / "prepared.json"
    if target.exists() and not force:
        return json.loads(target.read_text(encoding="utf-8")), 0.0
    started = time.time()
    doc = extract_pdf(
        PDF,
        render_dir=OUT / name / "renders",
        ocr_adapter=ProjectTesseract() if with_ocr else None,
        config=PDFExtractConfig(
            render_dpi=DPI,
            max_pages=10_000,
            max_pixels=MAX_PIXELS,
            checkpoint_dir=OUT / name / "ocr_checkpoint",
            tile_oversize=True,
            render_native=False,
        ),
    )
    dump(target, doc)
    return doc, time.time() - started


def chain(name: str, doc: dict) -> dict:
    """Run evidence -> routes -> facts over one prepared document."""
    count = doc["document"]["page_count"]
    scopes, missing = _pages(doc, count)
    index = {ref: rec for ref, rec in evidence_index(doc).items()
             if rec["method"] == scopes.get(rec["page"])}
    journal, journal_notes = native_journal(PDF, doc)
    index.update(journal)

    routes, notes, installations = discover(doc, index, distinct_sections=True)
    notes.extend(journal_notes)

    dump(OUT / name / "evidence.json", {
        "schema_version": "1.0",
        "document": dict(doc["document"]),
        "channels": {str(k): v for k, v in sorted(scopes.items())},
        "missing_pages": missing,
        "records": index,
        "counts": {"records": len(index), "pages": len(scopes), "missing": len(missing)},
    })

    dump(OUT / name / "routes.json", {
        "schema_version": "1.0",
        "document": dict(doc["document"]),
        "routes": routes,
        "notes": notes,
        "installations": installations,
        "journal_records": journal,
        "counts": {"routes": len(routes), "notes": len(notes),
                   "installations": len(installations), "sources": len(index)},
    })

    facts = extract_project_facts(doc, routes, index,
                                  climate_tables=numbered_climate_tables(PDF, doc, index))
    facts = verified_work_rows(PDF, facts)
    apparatus = _apparatus_ledger(PDF, doc, index, scopes)
    materials, diagnostics = _material_rows(PDF, doc, index)
    dump(OUT / name / "facts.json", {
        "document": dict(doc["document"]),
        "facts": facts,
        "materials": materials,
        "apparatus_ledger": apparatus,
        "material_diagnostics": diagnostics,
    })
    return {"pages": count, "channels": scopes, "missing": len(missing),
            "routes": len(routes), "notes": len(notes),
            "facts": len(facts), "materials": len(materials),
            "apparatus": sum(1 for r in apparatus["rows"] if r["publishable"])}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--force", action="store_true", help="re-run OCR even if prepared.json exists")
    parser.add_argument("--only", choices=["fresh-ocr", "no-ocr"], help="build one bundle")
    args = parser.parse_args(argv)

    summary = {}
    for name, with_ocr in (("fresh-ocr", True), ("no-ocr", False)):
        if args.only and args.only != name:
            continue
        doc, seconds = extract(name, with_ocr=with_ocr, force=args.force)
        stats = chain(name, doc)
        ocr_pages = sum(1 for v in stats["channels"].values() if v == "ocr")
        stats.update(extract_seconds=round(seconds, 1), ocr_pages=ocr_pages, bundle=str(OUT / name))
        summary[name] = stats

    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
