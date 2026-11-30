"""Verified visual readings, bound to a PDF/page/render/region and raw OCR."""
from __future__ import annotations

import hashlib
from pathlib import Path

from .decision_rules import load_supplemental_policy


def corrected_reading(document_sha256, page, span, field_key):
    for correction in load_supplemental_policy('visual_corrections.v1.json')['corrections']:
        if (correction['document_sha256'] != document_sha256
                or correction['page'] != page['page'] or correction['field_key'] != field_key
                or correction['raw_text'] != span['text']
                or tuple(correction['bbox_px']) != tuple(span.get('bbox_px') or ())
                or correction['dpi'] != page.get('render', {}).get('dpi')):
            continue
        render = Path(page.get('render', {}).get('path', ''))
        if not render.is_file() or hashlib.sha256(render.read_bytes()).hexdigest() != correction['render_sha256']:
            continue
        return correction
    return None
