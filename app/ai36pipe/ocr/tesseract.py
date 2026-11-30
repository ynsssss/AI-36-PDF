"""Local Tesseract OCR: whole-page and tiled recognition plus TSV parsing.

Copied from the original project's ``project_ocr`` and ``ocr_refinement``
modules. No network access and no provider calls are involved anywhere here.
"""
from __future__ import annotations

import csv
import io
import math
import os
import re
import statistics
import subprocess
from collections import defaultdict


class ProjectTesseract:
    """Bounded local Tesseract adapter used by the extraction layer."""

    config = {'languages': 'rus+eng', 'psm': 11, 'adapter_revision': 1}

    def recognize(self, image_path, *, page, config):
        result = subprocess.run(
            ['tesseract', str(image_path), 'stdout', '-l', config['languages'],
             '--psm', str(config['psm']), 'tsv'],
            env={**os.environ, 'OMP_THREAD_LIMIT': '2'},
            capture_output=True, text=True, check=True, timeout=75,
        )
        return parse_tesseract_tsv(result.stdout)


# A descriptive alias for callers that think of the engine, not the project.
LocalTesseract = ProjectTesseract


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
        lines[tuple(row[key] for key in ('page_num', 'block_num', 'par_num', 'line_num'))].append(
            {'text': row['text'].strip(), 'bbox_px': [left, top, left + width, top + height], 'score': score})
    all_words = [w for line in lines.values() for w in line]
    word_height = statistics.median(w['bbox_px'][3] - w['bbox_px'][1] for w in all_words) if all_words else 1
    # Do not fuse a designation/description or description/unit across a known
    # table column merely because its last word is close to the next column.
    boundaries = []
    for w in all_words:
        if re.fullmatch('Обозначение', w['text'], re.I):
            boundaries.append((w['bbox_px'][2] + .5 * word_height, w['bbox_px'][3]))
        elif re.fullmatch(r'(?:Ед|Ed|Eд)\.', w['text'], re.I):
            boundaries.append((w['bbox_px'][0] - .3 * word_height, w['bbox_px'][3]))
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
                    > 1.5 * max(word['bbox_px'][3] - word['bbox_px'][1],
                                groups[-1][-1]['bbox_px'][3] - groups[-1][-1]['bbox_px'][1])):
                groups.append([])
            groups[-1].append(word)
        for group in groups:
            result.append({'text': ' '.join(w['text'] for w in group),
                           'score': min(w['score'] for w in group),
                           'bbox_px': [min(w['bbox_px'][0] for w in group), min(w['bbox_px'][1] for w in group),
                                       max(w['bbox_px'][2] for w in group), max(w['bbox_px'][3] for w in group)]})
    return sorted(result, key=lambda b: (b['bbox_px'][1], b['bbox_px'][0]))


def recognize_tiles(page, number, directory, dpi, cap, adapter, config):
    """OCR overlapping clips; emit only each tile's core detections in page pixels."""
    from math import isqrt
    import pymupdf

    side = isqrt(cap) - 2  # PyMuPDF rounds both pixmap bounds to integers.
    if side < 128:
        raise ValueError('OCR raster cap is below minimum tile size')
    halo = min(96, side // 8)
    step = side - 2 * halo
    scale = dpi / 72
    matrix = pymupdf.Matrix(scale, scale)
    bounds = (page.rect * matrix).irect
    if ((bounds.width + step - 1) // step) * ((bounds.height + step - 1) // step) > 256:
        raise ValueError('Page exceeds the OCR tile count limit')
    blocks = []
    for y in range(bounds.y0, bounds.y1, step):
        for x in range(bounds.x0, bounds.x1, step):
            clip = pymupdf.Rect((x - halo) / scale, (y - halo) / scale,
                                (x + step + halo) / scale, (y + step + halo) / scale) & page.rect
            if (clip * matrix).irect.get_area() > cap:
                raise ValueError('OCR tile exceeded raster budget')
            pix = page.get_pixmap(matrix=matrix, clip=clip, alpha=False)
            tile = directory / f'page_{number:04d}_{dpi}dpi_tile_{x}_{y}.png'
            pix.save(tile)
            dx, dy = pix.x, pix.y
            del pix
            for block in adapter.recognize(tile, page=number, config=config):
                x0, y0, x1, y1 = block['bbox_px']
                if x <= dx + (x0 + x1) / 2 < x + step and y <= dy + (y0 + y1) / 2 < y + step:
                    blocks.append({**block, 'bbox_px': [x0 + dx, y0 + dy, x1 + dx, y1 + dy]})
    return sorted(blocks, key=lambda b: (b['bbox_px'][1], b['bbox_px'][0]))
