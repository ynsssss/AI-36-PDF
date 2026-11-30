"""Bounded local numeric rechecks; never mutate source evidence or allocate it.

Agreement concerns literal numbers only, not units, CRS or support allocation.
"""
from __future__ import annotations

from decimal import Decimal
import copy
import hashlib
import io
import json
import math
from pathlib import Path
import re
import subprocess


def _number(value):
    text = str(value).strip()
    return Decimal(text.replace(',', '.')) if re.fullmatch(r'[0-9]+(?:[.,][0-9]+)?', text) else None


def select_consensus(candidates, attempts):
    """Require unique two-view agreement, not duplicate images or decimal repair."""
    votes = {}
    for attempt in attempts:
        value = _number(attempt.get('value', ''))
        if value is not None:
            votes.setdefault(value, []).append(attempt)
    qualified = []
    for value, group in votes.items():
        if any(a['image_sha256'] != b['image_sha256'] and
               a['preprocess'] != b['preprocess'] for a in group for b in group):
            qualified.append(value)
    if len(qualified) != 1:
        return None
    return next((c for c in candidates if _number(c) == qualified[0]), None)


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _json_bytes(data):
    return json.dumps(data, sort_keys=True, ensure_ascii=False, allow_nan=False).encode('utf-8')


def _file_digest(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def verify_numeric_cells(extracted, logical_rows, *, output_dir):
    """Recheck conflicts against original 150dpi or 200dpi render pixels.

    At most 64 cells, four bounded crops each (maximum 256x128 source pixels).
    Checkpoints are content addressed and verified on reuse. Errors remain
    evidence with no vote. No original evidence, workbook or input is changed.
    """
    from PIL import Image, ImageOps

    rows = logical_rows['rows'] if isinstance(logical_rows, dict) else logical_rows
    cells = []
    seen = set()
    for row in rows:
        for evidence in row.get('quantity_evidence', []):
            candidates = list(dict.fromkeys(str(e['raw_text']) for e in
                [evidence] + evidence.get('prior_readings', []) if _number(e.get('raw_text', '')) is not None))
            if len({_number(c) for c in candidates}) < 2:
                continue
            key = (row['page'], tuple(evidence['bbox_px']))
            if key not in seen:
                cells.append((row['page'], evidence, candidates))
                seen.add(key)
    if len(cells) > 64:
        raise ValueError('Numeric verification limited to 64 conflicting cells')
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    pages = {p['page']: p for p in extracted['pages']}
    version = subprocess.run(['tesseract', '--version'], capture_output=True, text=True,
                             timeout=10, check=True).stdout.splitlines()[0]
    reports = []
    for page_number, evidence, candidates in cells:
        page = pages[page_number]
        dpi = page['render']['dpi']
        if type(dpi) is not int or dpi not in {150, 200}:
            raise ValueError('Expected original 150dpi or 200dpi rendered image')
        source = Path(page['render']['path'])
        source_hash = _file_digest(source)
        box = list(evidence['bbox_px'])
        if (len(box) != 4 or not all(math.isfinite(v) for v in box)
                or not 0 <= box[0] < box[2] or not 0 <= box[1] < box[3]):
            raise ValueError('Invalid numeric bounding box')
        # Include all source boxes: an older recognizer may include a faint comma
        # that the newer tight glyph box excludes. No decimal is inferred.
        boxes = [box] + [e['bbox_px'] for e in evidence.get('prior_readings', [])]
        union = [math.floor(min(b[0] for b in boxes)), math.floor(min(b[1] for b in boxes)),
                 math.ceil(max(b[2] for b in boxes)), math.ceil(max(b[3] for b in boxes))]
        report = {'page': page_number, 'bbox_px': box, 'candidates': candidates,
                  'attempts': [], 'selected_value': None}
        with Image.open(source) as image:
            if not 0 <= union[0] < union[2] <= image.width or not 0 <= union[1] < union[3] <= image.height:
                raise ValueError('Numeric box outside original render')
            for mode, padding, scale in [('gray', 3, 4), ('gray', 6, 5),
                                         ('threshold', 3, 4), ('threshold', 6, 5)]:
                crop_box = [max(0, union[0]-padding), max(0, union[1]-padding),
                            min(image.width, union[2]+padding), min(image.height, union[3]+padding)]
                if crop_box[2]-crop_box[0] > 256 or crop_box[3]-crop_box[1] > 128:
                    raise ValueError('Numeric crop exceeds bounded cell dimensions')
                crop = image.crop((crop_box[0], crop_box[1], crop_box[2], crop_box[3])).convert('L')
                crop = crop.resize((crop.width*scale, crop.height*scale), Image.Resampling.LANCZOS)
                if mode == 'threshold':
                    crop = crop.point([0]*180 + [255]*76)
                crop = ImageOps.expand(crop, border=20, fill=255)
                buffer = io.BytesIO()
                crop.save(buffer, format='PNG')
                encoded = buffer.getvalue()
                preprocess = {'mode': mode, 'padding_px': padding, 'scale': scale,
                              'threshold': 180 if mode == 'threshold' else None,
                              'resize': 'lanczos', 'white_border_px': 20}
                config = {'language': 'eng', 'psm': 7, 'whitelist': '0123456789,.', 'timeout_s': 20}
                identity = {'document_sha256': extracted['document']['sha256'], 'page': page_number,
                            'bbox_px': box, 'crop_bbox_px': crop_box, 'source_sha256': source_hash,
                            'preprocess': preprocess, 'engine': version, 'config': config,
                            'image_sha256': _digest(encoded), 'candidates': candidates}
                if dpi != 150:
                    identity['render_dpi'] = dpi  # Preserve legacy 150dpi checkpoint keys.
                key = _digest(_json_bytes(identity))
                crop_path, checkpoint = output / (key+'.png'), output / (key+'.json')
                if crop_path.exists():
                    if _file_digest(crop_path) != identity['image_sha256']:
                        raise ValueError('Numeric crop integrity failure')
                else:
                    with crop_path.open('xb') as stream:
                        stream.write(encoded)
                if checkpoint.exists():
                    stored = json.loads(checkpoint.read_text())
                    attempt = stored['attempt']
                    if (attempt['identity'] != identity or stored['attempt_sha256'] != _digest(_json_bytes(attempt))):
                        raise ValueError('Numeric checkpoint integrity failure')
                else:
                    attempt = {'identity': identity, 'engine': version, 'config': config,
                               'crop_bbox_px': crop_box, 'image_sha256': identity['image_sha256'],
                               'preprocess': preprocess, 'image': crop_path.name, 'output': '', 'value': None}
                    try:
                        process = subprocess.run(['tesseract', str(crop_path), 'stdout', '-l', 'eng',
                            '--psm', '7', '-c', 'tessedit_char_whitelist=0123456789,.'],
                            capture_output=True, text=True, timeout=20, check=False)
                        attempt.update(output=process.stdout, stderr=process.stderr, returncode=process.returncode)
                        if process.returncode == 0 and _number(process.stdout.strip()) is not None:
                            attempt['value'] = process.stdout.strip()
                    except (OSError, subprocess.TimeoutExpired) as error:
                        attempt['error'] = type(error).__name__
                    with checkpoint.open('x', encoding='utf-8') as stream:
                        json.dump({'attempt': attempt, 'attempt_sha256': _digest(_json_bytes(attempt))},
                                  stream, ensure_ascii=False, allow_nan=False)
                report['attempts'].append(attempt)
        report['selected_value'] = select_consensus(candidates, report['attempts'])
        reports.append(report)
    return reports


def annotate_numeric_rows(logical_rows, reports):
    """Attach verified readings without overwriting raw OCR or assigning parents."""
    rows = copy.deepcopy(logical_rows)
    lookup = {(r['page'], tuple(r['bbox_px'])): r for r in reports}
    for row in rows:
        pending = False
        confirmed = []
        for evidence in row.get('quantity_evidence', []):
            variants = {_number(e['raw_text']) for e in [evidence] + evidence.get('prior_readings', [])}
            variants.discard(None)
            if len(variants) < 2:
                continue
            report = lookup.get((row['page'], tuple(evidence['bbox_px'])))
            selected = report.get('selected_value') if report else None
            if selected is None:
                pending = True
                continue
            if _number(selected) not in variants:
                raise ValueError('Numeric verification does not match source candidates')
            reviewed = {_number(r.get('normalized_value', ''))
                        for r in evidence.get('source_review_readings', [])}
            reviewed.discard(None)
            if reviewed and reviewed != {_number(selected)}:
                # Agreement between OCR preprocessings is not authority to
                # erase a contrary reading of the original source pixels.
                evidence['ocr_consensus_value'] = selected
                evidence['verification_status'] = 'source_review_disagreement'
                pending = True
                continue
            evidence['verified_value'] = selected
            evidence['verification_status'] = 'numeric_consensus_verified'
            confirmed.append(selected)
        if confirmed and not pending and row['status'] == 'conflicting_ocr_quantity':
            if row.get('scope') == 'support_category':
                row['status'] = 'category_values_numeric_verified'
            elif len(row.get('quantity_evidence', [])) == 1 and row.get('unit_raw'):
                row['verified_quantity_raw'] = confirmed[0]
                row['status'] = 'numeric_consensus_verified'
    return rows
