"""The three MVP stages, wired together without the old project pipeline.

Stage 1  extract  -> ``extracted.json`` (native text plus local Tesseract OCR)
Stage 2  index    -> ``evidence.json``   (one trusted channel per page)
Stage 3  routes   -> ``routes.json``     (route discovery and local enrichers)

The module is import-safe on a host without PyMuPDF as long as no stage is
called; the import of PyMuPDF happens inside the extraction function.
"""
from __future__ import annotations

from pathlib import Path

from .evidence.index import build_evidence, filtered_sources
from .jsonio import dump_json, load_json, sha256_file
from .ocr.extract import PDFExtractConfig, extract_pdf
from .ocr.tesseract import ProjectTesseract
from .routes.dedicated import attach_dedicated_marks
from .routes.discover import discover
from .routes.extent import attach_wire_extents
from .routes.journal import native_journal

DEFAULT_DPI = 150
DEFAULT_MAX_PIXELS = 20_000_000


def page_count(pdf: str | Path) -> int:
    import pymupdf

    with pymupdf.open(Path(pdf)) as document:
        return len(document)


def _portable_render_paths(doc, out: Path) -> None:
    """Record render paths relative to the output directory.

    Absolute container paths are useless when the artifact is inspected on the
    host. Only paths that really live under ``out`` are rewritten.
    """
    root = out.resolve()
    for page in doc['pages']:
        value = (page.get('render') or {}).get('path')
        if not value:
            continue
        try:
            page['render']['path'] = str(Path(value).resolve().relative_to(root))
        except ValueError:
            pass


def extract(pdf: str | Path, out: str | Path, *, dpi: int = DEFAULT_DPI,
            max_pages: int | None = None, max_pixels: int = DEFAULT_MAX_PIXELS,
            pages: tuple[int, ...] | None = None, ocr: bool = True):
    """Stage 1: extract native text and OCR every non-usable page locally."""
    pdf, out = Path(pdf).expanduser().resolve(), Path(out).expanduser().resolve()
    out.mkdir(parents=True, exist_ok=True)
    count = page_count(pdf)
    adapter = ProjectTesseract() if ocr else None
    doc = extract_pdf(
        pdf,
        render_dir=out / 'renders',
        ocr_adapter=adapter,
        config=PDFExtractConfig(
            render_dpi=dpi,
            max_pages=count if max_pages is None else max_pages,
            max_pixels=max_pixels,
            ocr_pages=pages,
            checkpoint_dir=out / 'ocr_checkpoint',
            tile_oversize=True,
            # Only pages that need OCR are rendered; native text needs no image.
            render_native=False,
        ),
    )
    _portable_render_paths(doc, out)
    dump_json(out / 'extracted.json', doc)
    return doc


def index(doc, out: str | Path):
    """Stage 2: persist the trusted evidence index for one extracted document."""
    evidence = build_evidence(doc)
    dump_json(Path(out) / 'evidence.json', evidence)
    return evidence


def routes(doc, evidence, *, pdf: str | Path | None = None):
    """Stage 3: discover routes, then run the local route enrichers.

    ``pdf`` enables the ruled cable journal and the two geometry-based local
    enrichers. Without it, discovery still runs on text evidence alone.
    """
    sources = filtered_sources(evidence)
    journal, journal_notes = {}, []
    if pdf is not None:
        pdf = Path(pdf).expanduser().resolve()
        if sha256_file(pdf) != doc['document']['sha256']:
            raise ValueError('PDF hash does not match the extracted document')
        journal, journal_notes = native_journal(pdf, doc)
        sources.update(journal)
    found, notes, installations = discover(doc, sources, distinct_sections=True)
    notes.extend(journal_notes)
    if pdf is not None:
        # Enrichers only add readings that a source states explicitly; they
        # never guess a missing owner, length or mark.
        attach_dedicated_marks(found, sources, notes)
        attach_wire_extents(pdf, sources, found, notes)
    return {
        'schema_version': '1.0',
        'document': dict(doc['document']),
        'routes': found,
        'notes': notes,
        'installations': installations,
        'journal_records': journal,
        'counts': {
            'routes': len(found),
            'notes': len(notes),
            'installations': len(installations),
            'sources': len(sources),
            'journal_records': len(journal),
        },
    }


def load_extraction(path: str | Path) -> dict:
    doc = load_json(path)
    if doc.get('schema_version') != '1.0' or 'document' not in doc or 'pages' not in doc:
        raise ValueError(f'not an extracted document: {path}')
    return doc


def load_evidence(path: str | Path) -> dict:
    evidence = load_json(path)
    if not isinstance(evidence.get('records'), dict):
        raise ValueError(f'not an evidence index: {path}')
    return evidence


def all_stages(pdf: str | Path, out: str | Path, *, prepared: str | Path | None = None,
               dpi: int = DEFAULT_DPI, max_pages: int | None = None,
               max_pixels: int = DEFAULT_MAX_PIXELS,
               pages: tuple[int, ...] | None = None):
    """Run all three stages and publish ``mvp_report.json``."""
    pdf, out = Path(pdf).expanduser().resolve(), Path(out).expanduser().resolve()
    out.mkdir(parents=True, exist_ok=True)
    digest = sha256_file(pdf)
    if prepared is not None:
        doc = load_extraction(prepared)
        if doc['document']['sha256'] != digest:
            raise ValueError('prepared extraction was built from a different PDF')
        _portable_render_paths(doc, out)
        dump_json(out / 'extracted.json', doc)
        source = 'prepared'
    else:
        doc = extract(pdf, out, dpi=dpi, max_pages=max_pages,
                      max_pixels=max_pixels, pages=pages)
        source = 'local_ocr'
    evidence = index(doc, out)
    bundle = routes(doc, evidence, pdf=pdf)
    dump_json(out / 'routes.json', bundle)

    report = {
        'schema_version': '1.0',
        'status': 'ok',
        'extraction_source': source,
        'pdf': {'path': str(pdf), 'sha256': digest,
                'page_count': doc['document']['page_count']},
        'counts': {
            **evidence['counts'],
            'routes': bundle['counts']['routes'],
            'notes': bundle['counts']['notes'],
            'installations': bundle['counts']['installations'],
            'journal_records': bundle['counts']['journal_records'],
        },
        'routes': [
            {'id': route['id'], 'name': route['name'], 'kind': route['kind'],
             'voltage': route['voltage'], 'feeder': route['feeder'],
             'supply': route['supply'], 'scope': route.get('scope'),
             'refs': route.get('refs', [])}
            for route in bundle['routes']
        ],
        'artifacts': {
            'extracted': 'extracted.json',
            'evidence': 'evidence.json',
            'routes': 'routes.json',
            'renders': 'renders/',
            'ocr_checkpoint': 'ocr_checkpoint/',
        },
    }
    dump_json(out / 'mvp_report.json', report)
    return report
