"""Reconstruct conservative logical OCR table rows without support allocation.

Header geometry defines columns; explicit position cells define row starts.
Quantities remain literal evidence, including unresolved category expressions.
"""
from __future__ import annotations

import math
import re
import statistics
from decimal import Decimal


_NUMBER = re.compile(r'\d+(?:[.,]\d+)?')


def reconstruct_engineering_rows(extracted: dict, *, visual_corrections=(), native_layout=None) -> dict:
    """Return grounded logical table rows and unresolved-evidence issues.

    No page numbers, catalogue substitutions, quantity arithmetic or operational
    parent associations are used. OCR blocks are never modified.
    """
    rows, issues = [], []
    for page in extracted.get('pages', []):
        records = []
        blocks = page.get('ocr', {}).get('blocks', [])
        source = 'ocr'
        scale = 1.0
        if not blocks and page.get('native_text', {}).get('blocks'):
            source = 'native_text'
            dpi = page.get('render', {}).get('dpi')
            if not isinstance(dpi, (int, float)) or not math.isfinite(dpi) or dpi <= 0:
                issues.append({'code': 'native_coordinate_scale_required', 'page': page.get('page'), 'block_indices': []})
                continue
            scale = dpi / 72
            blocks = page['native_text']['blocks']
        for i, block in enumerate(blocks):
            box = []
            try:
                box = [float(v) * scale for v in block['bbox_pt' if source == 'native_text' else 'bbox_px']]
                valid = len(box) == 4 and all(map(math.isfinite, box)) and box[2] > box[0] and box[3] > box[1]
            except (KeyError, TypeError, ValueError, OverflowError):
                valid = False
            if not valid:
                issues.append({'code': 'invalid_bbox', 'page': page.get('page'),
                               'block_indices': [i] if source == 'ocr' else [],
                               'native_block_indices': [i] if source == 'native_text' else []})
                continue
            text = str(block.get('text') or '').strip()
            if text:
                record = {'i': i, 't': text, 'raw': text, 'b': box, 'x': (box[0]+box[2])/2, 'y': (box[1]+box[3])/2}
                # Saved source-bound readings may repair header recognition or
                # retain a numeric disagreement, but never overwrite raw cells.
                for correction in visual_corrections:
                    if (source == 'ocr' and correction.get('document_sha256') == extracted.get('document', {}).get('sha256')
                            and correction.get('page') == page.get('page')
                            and correction.get('field_key') in {'logical_table.header', 'logical_table.quantity'}
                            and correction.get('raw_text') == text
                            and correction.get('bbox_px') == block['bbox_px']
                            and correction.get('dpi') == page.get('render', {}).get('dpi')):
                        import hashlib
                        from pathlib import Path
                        render = Path(page.get('render', {}).get('path', ''))
                        if render.is_file() and hashlib.sha256(render.read_bytes()).hexdigest() == correction.get('render_sha256'):
                            if correction['field_key'] == 'logical_table.header':
                                record['t'] = correction['normalized_value']
                            else:
                                record.setdefault('source_review_readings', []).append(correction)
                            record['visual_correction'] = correction
                records.append(record)
        if not records:
            continue
        h = statistics.median(r['b'][3]-r['b'][1] for r in records)
        titles = [r for r in records if re.search(r'спецификац|ве[дб]омость\s+о[бд][ъь]?[её]мов\s+ра[бд]от', r['t'], re.I)]
        for title in titles:
            if source == 'native_text':
                from .native_specifications import native_specification_rows
                composite = native_specification_rows(
                    page, blocks, records, title, scale,
                    visual_corrections=visual_corrections,
                    document_sha256=extracted.get('document', {}).get('sha256'), native_layout=native_layout)
                if composite is not None:
                    rows.extend(composite['rows'])
                    issues.extend(composite['issues'])
                    continue
            if source == 'native_text' and _native_composite_work(page, blocks, records, title, scale, rows, issues):
                continue
            def layout_issue(code, selected=None):
                bottom = min((t['y'] for t in titles if t['y'] > title['y']), default=math.inf)
                selected = selected if selected is not None else [r for r in records if title['y'] <= r['y'] < bottom]
                indices = sorted({r['i'] for r in selected})
                issues.append({'code': code, 'page': page.get('page'), 'evidence_source': source,
                    'block_indices': indices if source == 'ocr' else [],
                    'native_block_indices': indices if source == 'native_text' else [],
                    'raw_text': '\n'.join(r['raw'] for r in sorted(selected, key=lambda r: (r['y'],r['x']))),
                    'source_blocks': [{('block_index' if source == 'ocr' else 'native_block_index'): i,
                        'raw_text': blocks[i].get('text'),
                        ('bbox_px' if source == 'ocr' else 'bbox_pt'): blocks[i].get('bbox_px' if source == 'ocr' else 'bbox_pt')} for i in indices]})
            near = [r for r in records if title['y'] < r['y'] < title['y']+8*h]
            names = [r for r in near if re.search('наимен', r['t'], re.I)]
            qheads = [r for r in near if re.match(r'кол[.\-]|кол$', r['t'], re.I)]
            if (not names or not qheads) and len(titles) == 1 and re.search('ве[дб]омость', title['t'], re.I):
                # Some sheets name the work schedule in the bottom title block.
                # Only one explicit header band may precede that footer title.
                prior_names = [r for r in records if r['y'] < title['y'] and re.fullmatch(r'Наименование(?:\s+вида\s+работ)?', r['t'], re.I)]
                if len(prior_names) == 1:
                    near = [r for r in records if abs(r['y'] - prior_names[0]['y']) < 2.8 * h]
                    names = prior_names
                    qheads = [r for r in near if re.match(r'кол[.\-]|кол$', r['t'], re.I)]
            if not names or not qheads:
                layout_issue('unsupported_table_headers')
                continue
            name = min(names, key=lambda r: r['y'])
            heads = [r for r in near if abs(r['y']-name['y']) < 2.8*h]
            qheads = sorted([r for r in qheads if r in heads], key=lambda r: r['x'])
            if not qheads:
                layout_issue('quantity_header_not_aligned')
                continue
            pos = next((r for r in heads if re.search('поз|п/п|n/n|n/|№|n[°º]', r['t'], re.I)), None)
            unit = next((r for r in heads if re.match(r'(?:ед|ed)[.\s]|едизм', r['t'], re.I)), None)
            material = next((r for r in heads if re.search('обознач|материал', r['t'], re.I)), None)
            if not pos:
                layout_issue('table_position_header_missing')
                continue
            if unit is None:
                # An unreadable unit header is not a licence to read arbitrary
                # numeric cells: infer only the narrow gap before quantity.
                candidates = [r for r in heads if name['b'][2] < r['x'] < qheads[0]['b'][0]]
                unit = min(candidates, key=lambda r: qheads[0]['x']-r['x'], default=None)
            top = max(name['b'][3], pos['b'][3], *(q['b'][3] for q in qheads))
            if unit:
                top = max([top] + [r['b'][3] for r in records if top <= r['y'] <= top+h and abs(r['x']-unit['x']) < h and re.fullmatch(r'изм\.', r['t'], re.I)])
            # Subheaders below a repeated quantity heading belong to categories.
            category_headers = {q['i']: [r for r in records if top < r['y'] < top+3*h and abs(r['x']-q['x']) < .9*h] for q in qheads} if len(qheads)>1 else {}
            if category_headers:
                top = max([top] + [r['b'][3] for group in category_headers.values() for r in group])
            left = pos['b'][0] - h
            right = max(r['b'][2] for r in heads)+h
            body = sorted([r for r in records if r['b'][1] >= top and left <= r['x'] <= right], key=lambda r: (r['y'], r['x']))
            kept, previous = [], top
            for r in body:
                if r['y']-previous > 5*h or re.match(r'\*[- ]|\d{4}/', r['t']):
                    break
                kept.append(r)
                previous = r['y']
            body = kept
            pos_right = pos['x'] + .5*h
            desc_left = material['b'][2]+.5*h if material else pos_right
            qtol = min([abs(a['x']-b['x'])/2 for a,b in zip(qheads,qheads[1:])] or [1.2*h])
            qtol = min(qtol, 1.2*h)
            def is_quantity(r):
                return any(abs(r['x']-q['x']) < qtol for q in qheads)
            def is_unit(r):
                return unit is not None and abs(r['x']-unit['x']) < 1.2*h
            anchors = [r for r in body if r['x'] < pos_right and _NUMBER.fullmatch(r['t'])]
            quantity_before_unit = unit is not None and qheads[-1]['x'] < unit['x'] and material is None
            if quantity_before_unit:
                # Keep unreadable position literals rather than merge two work rows.
                anchors = [r for r in body if r['x'] < pos_right and len(r['t']) <= 4
                           and any(is_quantity(q) and abs(q['y']-r['y']) < h for q in body)]
            # A numbered work can have an unnumbered route-length row first.
            for r in body:
                if is_quantity(r) and (not anchors or r['y'] < anchors[0]['y']-h) and _NUMBER.fullmatch(r['t']):
                    anchors.append(r)
            anchors.sort(key=lambda r: r['y'])
            work_bands = material is None and not quantity_before_unit and len(qheads) == 1 and re.search(
                r'ве[дб]омость\s+о[бд][ъь]?[её]мов\s+ра[бд]от', title['t'], re.I)
            if work_bands:
                # A missing position digit must not merge neighbouring work
                # items. Aligned quantity cells delimit rows independently.
                quantity_anchors = [r for r in body if is_quantity(r) and _NUMBER.fullmatch(r['t'])]
                # Preserve established position-led layouts when their inventory
                # is complete: midpoints can cut a wrapped description there.
                position_anchors = [r for r in body if r['x'] < pos_right and _NUMBER.fullmatch(r['t'])]
                invalid_position = any(Decimal(r['t'].replace(',', '.')) == 0 for r in position_anchors)
                work_bands = len(quantity_anchors) > len(anchors) or (
                    invalid_position and len(quantity_anchors) == len(position_anchors))
                if work_bands:
                    anchors = sorted(quantity_anchors, key=lambda r: r['y'])
            if not anchors:
                layout_issue('table_row_anchors_missing')
            inset = 1.4*h if material and re.search('обознач', material['t'], re.I) else .6*h
            for n, anchor in enumerate(anchors):
                start = top if n == 0 and not quantity_before_unit else anchor['y']-inset
                end = anchors[n+1]['y']-inset if n+1 < len(anchors) else anchor['y']+1.6*h
                if work_bands:
                    start = top if n == 0 else (anchors[n-1]['y'] + anchor['y']) / 2
                    end = (anchor['y'] + anchors[n+1]['y']) / 2 if n+1 < len(anchors) else anchor['y']+1.6*h
                group = [r for r in body if start <= r['y'] < end]
                # Section labels are context, not material names or continuations.
                group = [r for r in group if not re.search(r'строительно-монтажные\s+работы|^монтажные\s+работы|пуско.?наладочные\s+ра[бд]оты|^Монтаж$', r['t'], re.I)]
                if not group:
                    continue
                qs = [r for r in group if is_quantity(r)]
                us = [r for r in group if is_unit(r) and not is_quantity(r)]
                desc_right = min([q['b'][0] for q in qheads]+([unit['b'][0]] if unit else []))-.3*h
                descriptions = [r for r in group if desc_left <= r['b'][0] < desc_right and not is_quantity(r) and not is_unit(r)
                                and not re.fullmatch(r'[|│┃]+', r['t'])]
                marks = [r for r in group if material and pos_right <= r['b'][0] < desc_left and not is_quantity(r)]
                if not descriptions and not marks:
                    layout_issue('unparsed_table_position', group)
                    continue
                group.sort(key=lambda r: (r['y'], r['b'][0], r['i']))
                join = lambda rs: ' '.join(r['t'] for r in sorted(rs, key=lambda r: (r['y'], r['b'][0])))
                evidence = [{'raw_text': r['t'], 'block_index': r['i'], 'bbox_px': r['b'],
                             'header_block_indices': [q['i'] for q in qheads if abs(r['x']-q['x']) < qtol],
                             'category_raw': join(category_headers.get(min(qheads, key=lambda q: abs(r['x']-q['x']))['i'], [])) or None} for r in qs]
                prior = [b for refinement in page.get('ocr',{}).get('config',{}).get('region_refinements',[])
                         for b in refinement.get('prior_numeric_evidence',[])]
                disagrees = False
                for e, q in zip(evidence, qs):
                    nearby = [b for b in prior
                              if abs((b['bbox_px'][0]+b['bbox_px'][2])/2-q['x']) < .9*h
                              and abs((b['bbox_px'][1]+b['bbox_px'][3])/2-q['y']) < .9*h]
                    nearby.extend({'text': reading['normalized_value'], 'bbox_px': q['b']}
                                  for reading in q.get('source_review_readings', []))
                    e['source_review_readings'] = q.get('source_review_readings', [])
                    e['prior_readings'] = [{'raw_text':b['text'],'bbox_px':b['bbox_px']} for b in nearby]
                    if _NUMBER.fullmatch(q['t']):
                        disagrees |= any(_NUMBER.fullmatch(b['text']) and
                            Decimal(b['text'].replace(',','.')) != Decimal(q['t'].replace(',','.')) for b in nearby)
                readable = len(qheads)==1 and len(qs)==1 and bool(_NUMBER.fullmatch(qs[0]['t'])) and len(us)==1 and not _NUMBER.fullmatch(us[0]['t'])
                if quantity_before_unit and not _NUMBER.fullmatch(anchor['t']):
                    readable = False
                positions = [r for r in group if r['x'] < pos_right and _NUMBER.fullmatch(r['t'])]
                row = {'position_raw': (positions[0]['raw'] if len(positions) == 1 else None) if work_bands else anchor['raw'] if anchor['x'] < pos_right else None,
                       'visual_corrections': [r['visual_correction'] for r in [title, *heads] if 'visual_correction' in r],
                       'page': page.get('page'), 'block_indices': [r['i'] for r in group],
                       'bbox_px': [min(r['b'][0] for r in group), min(r['b'][1] for r in group), max(r['b'][2] for r in group), max(r['b'][3] for r in group)],
                       'raw_text': join(group), 'description_raw': join(descriptions), 'mark_raw': join(marks) or None,
                       'unit_raw': join(us) or None, 'quantity_raw': qs[0]['t'] if len(qheads)==1 and len(qs)==1 and _NUMBER.fullmatch(qs[0]['t']) else None,
                       'quantity_evidence': evidence, 'scope': 'support_category' if len(qheads)>1 else 'equipment' if material and re.search('обознач', material['t'], re.I) else 'support_type' if re.search('по опорам', ' '.join(r['t'] for r in records), re.I) else 'project_total',
                       'parent_reference': None, 'status': 'conflicting_ocr_quantity' if disagrees else 'readable' if readable else 'ambiguous',
                       'item_kind': 'work_row' if re.search('ве[дб]омость', title['t'], re.I) else 'specification_row',
                       'header_block_indices': [r['i'] for r in heads]}
                row['evidence_source'] = source
                row['source_blocks'] = [{('native_block_index' if source == 'native_text' else 'block_index'): r['i'], 'raw_text': r['raw'],
                    ('bbox_pt' if source == 'native_text' else 'bbox_px'): list(blocks[r['i']]['bbox_pt' if source == 'native_text' else 'bbox_px'])} for r in group]
                if source == 'native_text':
                    row['native_block_indices'] = row['block_indices']
                    row['block_indices'] = []
                    row['native_header_block_indices'] = row['header_block_indices']
                    row['header_block_indices'] = []
                    row['bbox_pt'] = [v / scale for v in row['bbox_px']]
                    row['coordinate_transform'] = {'from': 'pt', 'to': 'px', 'scale': scale}
                    for e in evidence:
                        e['native_block_index'] = e['block_index']
                        e['bbox_pt'] = list(blocks[e['block_index']]['bbox_pt'])
                        e['block_index'] = None
                        e['native_header_block_indices'] = e['header_block_indices']
                        e['header_block_indices'] = []
                rows.append(row)
                if not readable or disagrees:
                    issues.append({'code': 'logical_row_review_required', 'page': row['page'], 'block_indices': row['block_indices']})
    return {'rows': rows, 'issues': issues}

def _native_composite_work(page, blocks, records, title, scale, rows, issues):
    """Read whole native work blocks, never fabricate individual cell boxes.

    Line offsets are relative to the original block text. A rotated native
    schedule uses decreasing x as its reading direction; coordinates stay raw.
    """
    from .native_work_stream import native_work_stream
    stream = native_work_stream(page, blocks, records, title, scale)
    if stream is not None:
        rows.extend(stream['rows'])
        issues.extend(stream['issues'])
        return True
    if not re.fullmatch(r'ведомость\s+об[ъь]?[её]мов\s+работ', title['t'], re.I):
        return False
    rotated = title['b'][3] - title['b'][1] > title['b'][2] - title['b'][0]
    depth = (lambda r: -r['x']) if rotated else (lambda r: r['y'])
    cross = (lambda r: r['y']) if rotated else (lambda r: r['x'])
    bottom = min((depth(r) for r in records if depth(r) > depth(title)
                  and re.search(r'спецификац|ведомость\s+о[бд][ъь]?[её]мов\s+ра[бд]от', r['t'], re.I)), default=math.inf)
    candidates = [r for r in records if depth(title) < depth(r) < bottom
                  and re.search('Наименование вида работ', r['t'], re.I)]
    if not candidates:
        return False
    header = min(candidates, key=depth)
    compact = re.sub(r'\s+', '', header['t']).casefold()
    required = '№п/пнаименованиевидаработед.изм.кол.'
    # A notes heading may be a separate native block, including on rotated pages.
    if compact not in (required, required + 'примечание'):
        return False  # Existing unsupported-header diagnostics remain active.
    bounds = (header['b'][1], header['b'][3]) if rotated else (header['b'][0], header['b'][2])
    headers = [header['i']]
    for record in records:
        if abs(depth(record) - depth(header)) < 20 * scale and re.sub(r'\s+', '', record['t']).casefold() == 'примечание':
            headers.append(record['i'])
    for record in sorted(records, key=depth):
        if record['i'] in headers or not depth(header) < depth(record) < bottom or not bounds[0] <= cross(record) <= bounds[1]:
            continue
        raw = str(blocks[record['i']]['text'])
        lines = [(m.group().strip(), m.start(), m.end()) for m in re.finditer(r'[^\r\n]+', raw) if m.group().strip()]
        valid = (len(lines) >= 4 and re.fullmatch(r'[1-9]\d*', lines[0][0])
                 and lines[-2][0].casefold() in {'шт', 'шт.', 'м', 'м.', 'м2', 'м²', 'м3', 'м³', 'км', 'компл', 'компл.'}
                 and _NUMBER.fullmatch(lines[-1][0])
                 and all(not _NUMBER.fullmatch(line[0]) and re.search(r'[А-Яа-яA-Za-z]', line[0])
                         and line[0].casefold() not in {'шт', 'шт.', 'м', 'м.', 'км', 'компл', 'компл.'} for line in lines[1:-2]))
        if valid:
            quantity = Decimal(lines[-1][0].replace(',', '.'))
            valid = quantity > 0 and (not lines[-2][0].casefold().startswith(('шт', 'компл')) or quantity == quantity.to_integral_value())
        source_block = {'native_block_index': record['i'], 'raw_text': raw,
                        'bbox_pt': list(blocks[record['i']]['bbox_pt'])}
        if not valid:
            issues.append({'code': 'unparsed_table_position', 'page': page.get('page'),
                           'evidence_source': 'native_text', 'block_indices': [],
                           'native_block_indices': [record['i']], 'raw_text': raw,
                           'source_blocks': [source_block]})
            continue
        offsets = {'position': [lines[0][1], lines[0][2]],
                   'description': [lines[1][1], lines[-3][2]],
                   'unit': [lines[-2][1], lines[-2][2]],
                   'quantity': [lines[-1][1], lines[-1][2]]}
        rows.append({'page': page.get('page'), 'position_raw': lines[0][0],
                     'block_indices': [], 'native_block_indices': [record['i']],
                     'header_block_indices': [], 'native_header_block_indices': headers,
                     'evidence_source': 'native_text', 'source_blocks': [source_block],
                     'bbox_pt': list(blocks[record['i']]['bbox_pt']), 'bbox_px': list(record['b']),
                     'coordinate_transform': {'from': 'pt', 'to': 'px', 'scale': scale},
                     'raw_text': raw, 'description_raw': ' '.join(line[0] for line in lines[1:-2]),
                     'mark_raw': None, 'unit_raw': lines[-2][0], 'quantity_raw': lines[-1][0],
                     'quantity_evidence': [{'raw_text': lines[-1][0], 'block_index': None,
                                            'native_block_index': record['i'],
                                            'source_text_offsets': offsets['quantity'],
                                            'header_block_indices': [], 'native_header_block_indices': headers,
                                            'category_raw': None}],
                     'composite_proof': {'kind': 'native_work_block_lines', 'source_text_offsets': offsets},
                     'scope': 'project_total', 'parent_reference': None, 'status': 'readable',
                     'item_kind': 'work_row', 'visual_corrections': []})
    return True
