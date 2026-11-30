"""Command line for the rebuilt MVP: local OCR, evidence index, route discovery."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import pipeline
from .evidence.index import page_channels
from .jsonio import dump_json


def _pages(value):
    if value is None:
        return None
    try:
        numbers = tuple(int(part) for part in value.replace(' ', '').split(',') if part)
    except ValueError as exc:
        raise argparse.ArgumentTypeError('pages must be comma-separated integers') from exc
    if not numbers or any(number < 1 for number in numbers):
        raise argparse.ArgumentTypeError('pages must be positive 1-based numbers')
    return numbers


def _emit(value) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2))


def _ocr_summary(doc):
    channels, missing = page_channels(doc)
    return {
        'pages': doc['document']['page_count'],
        'native_text_pages': sum(method == 'native_text' for method in channels.values()),
        'ocr_pages': sum(method == 'ocr' for method in channels.values()),
        'missing_pages': missing,
    }


def _cmd_ocr(args) -> int:
    pdf = Path(args.pdf).expanduser().resolve()
    doc = pipeline.extract(pdf, args.out, dpi=args.dpi, max_pages=args.max_pages,
                           max_pixels=args.max_pixels, pages=args.pages, ocr=args.ocr)
    _emit({'stage': 'ocr', 'artifact': str(Path(args.out) / 'extracted.json'),
           **_ocr_summary(doc)})
    return 0


def _cmd_index(args) -> int:
    doc = pipeline.load_extraction(args.extracted)
    evidence = pipeline.index(doc, args.out)
    _emit({'stage': 'index', 'artifact': str(Path(args.out) / 'evidence.json'),
           **evidence['counts']})
    return 0


def _cmd_routes(args) -> int:
    doc = pipeline.load_extraction(args.extracted)
    evidence = pipeline.load_evidence(args.evidence)
    if doc['document']['sha256'] != evidence['document']['sha256']:
        raise ValueError('evidence index belongs to a different extracted document')
    bundle = pipeline.routes(doc, evidence, pdf=args.pdf)
    dump_json(Path(args.out) / 'routes.json', bundle)
    _emit({'stage': 'routes', 'artifact': str(Path(args.out) / 'routes.json'),
           **bundle['counts'],
           'route_names': [route['name'] for route in bundle['routes']]})
    return 0


def _cmd_all(args) -> int:
    report = pipeline.all_stages(args.pdf, args.out, prepared=args.prepared,
                                 dpi=args.dpi, max_pages=args.max_pages,
                                 max_pixels=args.max_pixels, pages=args.pages)
    _emit(report)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog='ai36pipe',
        description='Local PDF OCR, evidence index and route discovery (no network).')
    sub = parser.add_subparsers(dest='command', required=True)

    ocr = sub.add_parser('ocr', help='extract native text and OCR non-usable pages locally')
    ocr.add_argument('--pdf', required=True)
    ocr.add_argument('--out', required=True, help='output directory')
    ocr.add_argument('--dpi', type=int, default=pipeline.DEFAULT_DPI)
    ocr.add_argument('--max-pages', type=int, default=None,
                     help='maximum number of OCR pages (default: all document pages)')
    ocr.add_argument('--max-pixels', type=int, default=pipeline.DEFAULT_MAX_PIXELS)
    ocr.add_argument('--pages', type=_pages, default=None,
                     help='only OCR these 1-based pages, e.g. 3,4,5')
    ocr.add_argument('--no-ocr', dest='ocr', action='store_false',
                     help='native text only; do not run Tesseract')
    ocr.set_defaults(func=_cmd_ocr)

    idx = sub.add_parser('index', help='build evidence.json from extracted.json')
    idx.add_argument('--extracted', required=True)
    idx.add_argument('--out', required=True, help='output directory')
    idx.set_defaults(func=_cmd_index)

    routes = sub.add_parser('routes', help='discover routes from extraction and evidence')
    routes.add_argument('--extracted', required=True)
    routes.add_argument('--evidence', required=True)
    routes.add_argument('--pdf', default=None,
                       help='also read the cable journal and geometry-based extents')
    routes.add_argument('--out', required=True, help='output directory')
    routes.set_defaults(func=_cmd_routes)

    run = sub.add_parser('all', help='run all three stages')
    run.add_argument('--pdf', required=True)
    run.add_argument('--out', required=True, help='output directory')
    run.add_argument('--prepared', default=None,
                     help='use an already extracted JSON instead of running OCR')
    run.add_argument('--dpi', type=int, default=pipeline.DEFAULT_DPI)
    run.add_argument('--max-pages', type=int, default=None)
    run.add_argument('--max-pixels', type=int, default=pipeline.DEFAULT_MAX_PIXELS)
    run.add_argument('--pages', type=_pages, default=None)
    run.set_defaults(func=_cmd_all)
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (FileNotFoundError, ValueError, RuntimeError) as exc:
        print(f'error: {exc}', file=sys.stderr)
        return 1
