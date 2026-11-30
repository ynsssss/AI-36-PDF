"""Build the evidence index from an extracted document.

One record per source block, keyed by its stable reference. The page channel is
the single text source that the rest of the app may trust for that page: usable
native text wins; otherwise a successful OCR pass. Keeping only the winning
channel prevents an OCR copy of a native page from inventing a second opinion.
"""
from __future__ import annotations

from collections import Counter


def evidence_index(doc):
    """Every native/OCR block with its page, text, box and method."""
    records = {}
    for pg in doc['pages']:
        for method in ('native_text', 'ocr'):
            for i, b in enumerate((pg.get(method) or {}).get('blocks', [])):
                ref = f'p{pg["page"]}:{method}:{i}'
                records[ref] = {'ref': ref, 'page': pg['page'], 'text': b['text'],
                                'box': b.get('bbox_px', b.get('bbox_pt')), 'method': method}
    return records


def page_channels(doc):
    """Return the trusted channel per page and the pages with no usable text."""
    count = doc['document']['page_count']
    if [p['page'] for p in doc['pages']] != list(range(1, count + 1)):
        raise ValueError('page numbering in the extracted document is not continuous')
    channels, missing = {}, []
    for page in doc['pages']:
        native, ocr = page['native_text'], page['ocr']
        if native['status'] == 'usable' and native.get('blocks'):
            channels[page['page']] = 'native_text'
        elif ocr['status'] == 'success' and ocr.get('blocks'):
            channels[page['page']] = 'ocr'
        else:
            missing.append({'page': page['page'],
                            'reason': ocr.get('error') or 'Нет пригодного текста.'})
    return channels, missing


def build_evidence(doc):
    """The persisted evidence artifact (JSON-compatible)."""
    channels, missing = page_channels(doc)
    all_records = evidence_index(doc)
    selected = {ref: rec for ref, rec in all_records.items()
                if rec['method'] == channels.get(rec['page'])}
    methods = Counter(rec['method'] for rec in selected.values())
    return {
        'schema_version': '1.0',
        'document': dict(doc['document']),
        'channels': {str(page): method for page, method in sorted(channels.items())},
        'missing_pages': missing,
        'records': selected,
        'counts': {
            'records': len(selected),
            'native_text': methods.get('native_text', 0),
            'ocr': methods.get('ocr', 0),
            'pages': len(doc['pages']),
            'missing': len(missing),
        },
    }


def filtered_sources(evidence):
    """The page-channel records as route-discovery sources."""
    return dict(evidence.get('records') or {})
