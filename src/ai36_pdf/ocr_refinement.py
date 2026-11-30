"""Refine explicit pixel regions without increasing whole-page OCR memory limits."""
from __future__ import annotations

import copy
import csv
import hashlib
import io
import json
import math
import re
import statistics
import subprocess
from collections import defaultdict
from pathlib import Path

from .pdf_extract import _classify_extracted_page


def refine_ocr_regions(extracted, regions, *, output_dir, recognizer):
    """Return a new extraction; checkpoint each crop with source/config identity.

    Regions use the original rendered page's pixels. Recognized boxes are
    translated back into that coordinate space, never left as crop coordinates.
    Failed recognition raises without replacing the original extraction.
    """
    from PIL import Image

    result = copy.deepcopy(extracted)
    pages = {p['page']: p for p in result['pages']}
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    for index, region in enumerate(regions, 1):
        page = pages[region['page']]
        if page.get('ocr', {}).get('status') != 'success':
            raise ValueError('Region refinement requires successful original page OCR')
        source = Path(page['render']['path'])
        box = region['bbox_px']
        if (len(box) != 4 or any(type(v) is not int for v in box)
                or box[0] < 0 or box[1] < 0 or box[2] <= box[0] or box[3] <= box[1]):
            raise ValueError('Region must be an integer pixel rectangle')
        with Image.open(source) as image:
            if box[2] > image.width or box[3] > image.height:
                raise ValueError('Region exceeds rendered page bounds')
            crop = image.crop(tuple(box))
            image_hash = hashlib.sha256(source.read_bytes()).hexdigest()
            crop_path = output / f'region_{index:04d}.png'
            identity = {'document_sha256': extracted['document']['sha256'],
                        'page': region['page'], 'bbox_px': box, 'render_sha256': image_hash,
                        'engine': type(recognizer).__name__,
                        'prior_numeric_evidence': [b for b in page['ocr']['blocks']
                            if re.fullmatch(r'\d+(?:[.,]\d+)?', str(b.get('text','')).strip())
                            and box[0] <= (b['bbox_px'][0]+b['bbox_px'][2])/2 <= box[2]
                            and box[1] <= (b['bbox_px'][1]+b['bbox_px'][3])/2 <= box[3]],
                        'ocr_config': dict(recognizer.config)}
            checkpoint = output / f'region_{index:04d}.json'
            if checkpoint.exists():
                cached = json.loads(checkpoint.read_text())
                if cached['identity'] != identity:
                    raise ValueError('Region checkpoint identity mismatch; choose a new directory')
                blocks = cached['blocks']
                actual = hashlib.sha256(json.dumps(blocks, sort_keys=True, allow_nan=False).encode()).hexdigest()
                if cached.get('evidence_sha256') != actual:
                    raise ValueError('Region checkpoint evidence integrity failure')
            else:
                if crop_path.exists():
                    with Image.open(crop_path) as previous:
                        if previous.size != crop.size or previous.tobytes() != crop.tobytes():
                            raise ValueError('Existing crop differs; choose a new directory')
                else:
                    with crop_path.open('xb') as stream:
                        crop.save(stream, format='PNG')
                blocks = list(recognizer.recognize(crop_path, page=region['page'], config={}))
                for block in blocks:
                    b = block['bbox_px']
                    if (len(b) != 4 or not all(math.isfinite(v) for v in b)
                            or not 0 <= b[0] < b[2] <= crop.width
                            or not 0 <= b[1] < b[3] <= crop.height):
                        raise ValueError('OCR returned a box outside its crop')
                with checkpoint.open('x', encoding='utf-8') as stream:
                    block_hash = hashlib.sha256(json.dumps(blocks, sort_keys=True, allow_nan=False).encode()).hexdigest()
                    json.dump({'identity': identity, 'blocks': blocks, 'evidence_sha256': block_hash},
                              stream, ensure_ascii=False, allow_nan=False)
        translated = []
        for block in blocks:
            b = block['bbox_px']
            translated.append({**block, 'bbox_px': [b[0]+box[0], b[1]+box[1], b[2]+box[0], b[3]+box[1]]})
        outside = [b for b in page['ocr']['blocks']
                   if not (box[0] <= (b['bbox_px'][0]+b['bbox_px'][2])/2 <= box[2]
                           and box[1] <= (b['bbox_px'][1]+b['bbox_px'][3])/2 <= box[3])]
        page['ocr']['blocks'] = sorted(outside + translated, key=lambda b: (b['bbox_px'][1], b['bbox_px'][0]))
        page['ocr']['config'].setdefault('original_engine', page['ocr'].get('engine'))
        page['ocr']['engine'] = 'CompositeOCR'
        page['ocr']['config'].setdefault('region_refinements', []).append(identity)
        page['classification'] = _classify_extracted_page(page)
        # Old reconstructed cells reference obsolete block indices. Do not reuse.
        page['tables'] = []
    return result


def parse_tesseract_tsv(tsv):
    """Merge adjacent words, retaining wide gaps between table columns."""
    lines = defaultdict(list)
    for row in csv.DictReader(io.StringIO(tsv), delimiter='\t', quoting=csv.QUOTE_NONE):
        if row.get('level') != '5' or not str(row.get('text', '')).strip():
            continue
        left, top, width, height = (int(row[key]) for key in ('left', 'top', 'width', 'height'))
        score = float(row['conf']) / 100
        if width <= 0 or height <= 0 or not math.isfinite(score) or not 0 <= score <= 1:
            continue
        lines[tuple(row[key] for key in ('page_num','block_num','par_num','line_num'))].append(
            {'text': row['text'].strip(), 'bbox_px': [left, top, left+width, top+height], 'score': score})
    all_words = [w for line in lines.values() for w in line]
    word_height = statistics.median(w['bbox_px'][3]-w['bbox_px'][1] for w in all_words) if all_words else 1
    # Do not fuse a designation/description or description/unit across a known
    # table column merely because its last word is close to the next column.
    boundaries = []
    for w in all_words:
        if re.fullmatch('Обозначение', w['text'], re.I):
            boundaries.append((w['bbox_px'][2] + .5*word_height, w['bbox_px'][3]))
        elif re.fullmatch(r'(?:Ед|Ed|Eд)\.', w['text'], re.I):
            boundaries.append((w['bbox_px'][0] - .3*word_height, w['bbox_px'][3]))
    result = []
    for words in lines.values():
        groups = []
        for word in sorted(words, key=lambda w: w['bbox_px'][0]):
            header_start = re.match(r'^(?:Кол[.\-]|Приме|Ед\.)', word['text'], re.I)
            separator = re.fullmatch(r'[-—–|]+', word['text'])
            after_separator = groups and re.fullmatch(r'[-—–|]+', groups[-1][-1]['text'])
            crossed_column = groups and any(word['bbox_px'][1] >= header_bottom
                                             and groups[-1][-1]['bbox_px'][0] < boundary <= word['bbox_px'][0]
                                             for boundary, header_bottom in boundaries)
            if (not groups or header_start or separator or after_separator or crossed_column
                    or word['bbox_px'][0] - groups[-1][-1]['bbox_px'][2]
                    > 1.5 * max(word['bbox_px'][3]-word['bbox_px'][1],
                                groups[-1][-1]['bbox_px'][3]-groups[-1][-1]['bbox_px'][1])):
                groups.append([])
            groups[-1].append(word)
        for group in groups:
            result.append({'text': ' '.join(w['text'] for w in group),
                           'score': min(w['score'] for w in group),
                           'bbox_px': [min(w['bbox_px'][0] for w in group), min(w['bbox_px'][1] for w in group),
                                       max(w['bbox_px'][2] for w in group), max(w['bbox_px'][3] for w in group)]})
    return sorted(result, key=lambda b: (b['bbox_px'][1], b['bbox_px'][0]))


class TesseractTableRecognizer:
    """Local alternative for small italic table text; no network or LLM."""
    config = {'languages': 'rus+eng', 'psm': 6, 'horizontal_line_kernel': 120,
              'vertical_line_kernel': 70, 'line_mask_dilation': 2,
              'engine': 'tesseract', 'token_merge_gap_heights': 1.5,
              'tokenization_revision': 5}

    def recognize(self, image_path, *, page, config):
        import cv2

        image = cv2.imread(str(image_path))
        if image is None:
            raise ValueError('Cannot read region image')
        mask = cv2.threshold(cv2.cvtColor(image, cv2.COLOR_BGR2GRAY), 180, 255, cv2.THRESH_BINARY_INV)[1]
        horizontal = cv2.morphologyEx(mask, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (120, 1)))
        vertical = cv2.morphologyEx(mask, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, 70)))
        lines = cv2.dilate(cv2.bitwise_or(horizontal, vertical), cv2.getStructuringElement(cv2.MORPH_RECT, (2, 2)))
        image[lines > 0] = 255
        cleaned = Path(image_path).with_suffix('.nogrid.png')
        encoded = cv2.imencode('.png', image)[1].tobytes()
        if not cleaned.exists():
            with cleaned.open('xb') as stream:
                stream.write(encoded)
        elif cleaned.read_bytes() != encoded:
            raise ValueError('Existing cleaned region differs')
        process = subprocess.run(['tesseract', str(cleaned), 'stdout', '-l', 'rus+eng', '--psm', '6', 'tsv'],
                                 capture_output=True, text=True, check=True, timeout=60)
        return parse_tesseract_tsv(process.stdout)
