"""Narrow header-bound native specification rows; no object allocation."""
import hashlib
import math
import re
from decimal import Decimal
from pathlib import Path


_NUMBER = re.compile(r'\d+(?:[.,]\d+)?')
_UNITS = {'шт', 'шт.', 'упак', 'упак.', 'м', 'м.', 'м2', 'м²', 'м3', 'м³', 'км', 'компл', 'компл.'}


def _corrected_split_specification_row(page, blocks, anchor, following, *, headers, scope, scale,
                                       correction, document_sha256):
    if (correction.get('document_sha256') != document_sha256 or correction.get('page') != page.get('page')
            or correction.get('field_key') != 'logical_table.native_specification_split'
            or correction.get('dpi') != page.get('render', {}).get('dpi')):
        return None
    by_index = {r['i']: r for r in [anchor, *following]}
    indices = correction.get('native_block_indices')
    if not isinstance(indices, list) or len(indices) < 2 or any(type(index) is not int for index in indices):
        return None
    if (indices != sorted(set(indices)) or indices[0] != anchor['i']
            or any(index not in by_index for index in indices)):
        return None
    source_records = [by_index[index] for index in indices]
    raw_text = ''.join(str(blocks[index]['text']) for index in indices)
    if correction.get('raw_text') != raw_text:
        return None
    bbox_px = [min(r['b'][0] for r in source_records), min(r['b'][1] for r in source_records),
               max(r['b'][2] for r in source_records), max(r['b'][3] for r in source_records)]
    if correction.get('bbox_px') != bbox_px:
        return None
    values = correction.get('normalized_value')
    spans = correction.get('source_text_spans')
    fields = {'position_raw', 'mark_raw', 'description_raw', 'unit_raw', 'quantity_raw'}
    if (not isinstance(values, dict) or set(values) != fields
            or any(not isinstance(values[field], str) or not values[field] for field in fields)
            or not isinstance(spans, dict) or set(spans) != fields):
        return None
    def normalize(value):
        return ' '.join(value.split()) if isinstance(value, str) else ''
    for field in fields:
        entries = spans[field]
        if not isinstance(entries, list) or not entries:
            return None
        pieces = []
        for entry in entries:
            if (not isinstance(entry, dict) or entry.get('native_block_index') not in indices
                    or not isinstance(entry.get('offsets'), list) or len(entry['offsets']) != 2):
                return None
            start, end = entry['offsets']
            raw = str(blocks[entry['native_block_index']]['text'])
            if (type(start) is not int or type(end) is not int or start < 0 or end <= start or end > len(raw)):
                return None
            pieces.append(raw[start:end].strip())
        if not values[field] or normalize(' '.join(pieces)) != normalize(values[field]):
            return None
    anchor_lines = [line.strip() for line in str(blocks[anchor['i']]['text']).splitlines() if line.strip()]
    if not anchor_lines or normalize(anchor_lines[0]) != normalize(values['position_raw']):
        return None
    if values['unit_raw'].casefold() not in _UNITS or not _NUMBER.fullmatch(values['quantity_raw']):
        return None
    last_lines = [line.strip() for line in str(blocks[indices[-1]]['text']).splitlines() if line.strip()]
    final_code = last_lines[-1].rstrip('*') if last_lines else ''
    if not final_code.isascii() or not final_code.isdigit() or len(final_code) < 4:
        return None
    render_path = page.get('render', {}).get('path')
    crop_path = correction.get('crop_path')
    if not isinstance(render_path, str) or not render_path or not isinstance(crop_path, str) or not crop_path:
        return None
    render = Path(render_path)
    crop = Path(crop_path)
    try:
        if (not render.is_file() or hashlib.sha256(render.read_bytes()).hexdigest() != correction['render_sha256']
                or not crop.is_file() or hashlib.sha256(crop.read_bytes()).hexdigest() != correction['crop_sha256']):
            return None
        from PIL import Image, ImageChops
        crop_box = correction['crop_bbox_px']
        if (not isinstance(crop_box, list) or len(crop_box) != 4
                or any(type(value) is not int for value in crop_box)
                or crop_box[0] < 0 or crop_box[1] < 0 or crop_box[2] <= crop_box[0] or crop_box[3] <= crop_box[1]):
            return None
        with Image.open(render) as image, Image.open(crop_path) as saved_crop:
            if crop_box[2] > image.width or crop_box[3] > image.height:
                return None
            expected_crop = image.crop(tuple(crop_box)).convert('RGBA')
            actual_crop = saved_crop.convert('RGBA')
            if expected_crop.size != actual_crop.size or ImageChops.difference(expected_crop, actual_crop).getbbox() is not None:
                return None
    except (KeyError, OSError, TypeError, ValueError, ImportError):
        return None
    quantity = Decimal(values['quantity_raw'].replace(',', '.'))
    unit = values['unit_raw']
    piece = unit.casefold() in {'шт', 'шт.', 'компл', 'компл.'}
    readable = quantity > 0 and (not piece or quantity == quantity.to_integral_value())
    source_blocks = [{'native_block_index': index, 'raw_text': str(blocks[index]['text']),
                      'bbox_pt': list(blocks[index]['bbox_pt'])} for index in indices]
    bbox_pt = [min(b['bbox_pt'][0] for b in source_blocks), min(b['bbox_pt'][1] for b in source_blocks),
               max(b['bbox_pt'][2] for b in source_blocks), max(b['bbox_pt'][3] for b in source_blocks)]
    quantity_span = spans['quantity_raw'][0]
    proof_spans = {field.removesuffix('_raw'): spans[field] for field in fields}
    return {
        'page': page['page'], **values, 'raw_text': raw_text,
        'block_indices': [], 'native_block_indices': indices,
        'header_block_indices': [], 'native_header_block_indices': headers,
        'evidence_source': 'native_text', 'source_blocks': source_blocks,
        'bbox_pt': bbox_pt, 'bbox_px': bbox_px,
        'coordinate_transform': {'from': 'pt', 'to': 'px', 'scale': scale},
        'composite_proof': {'kind': 'native_specification_split_blocks', 'source_text_spans': proof_spans},
        'quantity_evidence': [{'raw_text': values['quantity_raw'], 'block_index': None,
                               'native_block_index': quantity_span['native_block_index'],
                               'source_text_offsets': quantity_span['offsets'],
                               'header_block_indices': [], 'native_header_block_indices': headers,
                               'category_raw': None}],
        'scope': scope, 'parent_reference': None, 'item_kind': 'specification_row',
        'status': 'readable' if readable else 'ambiguous', 'visual_corrections': [correction],
    }


def _word_line_boxes(words, block, lines):
    """Match word geometry to the saved index, literal lines and block box."""
    grouped = {}
    for word in words:
        if word[5] == block.get('block_type'):
            grouped.setdefault(word[6], []).append(word)
    if len(grouped) != len(lines):
        return None
    boxes = []
    for (_, group), (text, _, _) in zip(sorted(grouped.items()), lines):
        group.sort(key=lambda w: w[7])
        if ' '.join(w[4] for w in group) != ' '.join(text.split()):
            return None
        box = [min(w[0] for w in group), min(w[1] for w in group),
               max(w[2] for w in group), max(w[3] for w in group)]
        if any(box[k] < block['bbox_pt'][k] - .02 for k in (0, 1)) or any(
                box[k] > block['bbox_pt'][k] + .02 for k in (2, 3)):
            return None
        boxes.append(box)
    return boxes


def _overlap_split(blocks, anchor, anchor_lines, description, lines, unit_index, headers, layout):
    """One physical rule must separate the mark suffix and product name."""
    if unit_index != 2:
        return None
    words, rules = layout
    left = _word_line_boxes(words, blocks[anchor['i']], anchor_lines)
    right = _word_line_boxes(words, blocks[description['i']], lines)
    if not left or not right:
        return None
    suffix, name, unit, quantity = right[:4]
    count_headers = [blocks[i]['bbox_pt'] for i in headers if blocks[i]['text'].strip().casefold() == 'кол-']
    if len(count_headers) != 1:
        return None
    count_header, = count_headers
    aligned = (left[0], name, unit, quantity)
    if not (left[0][2] < min(b[0] for b in left[1:]+[suffix])
            and name[2] < unit[0] < unit[2] < quantity[0]
            and count_header[0] <= quantity[0] < quantity[2] <= count_header[2]
            and min(b[3] for b in aligned) > max(b[1] for b in aligned)):
        return None
    x1 = max(b[2] for b in left[1:]+[suffix])
    y0, y1 = min(b[1] for b in left+right), max(b[3] for b in left+right)
    dividers = {(x, top, bottom) for x,top,bottom in rules
                if x1 < x < name[0] and top <= y0 and y1 <= bottom}
    if len(dividers) != 1:
        return None
    rule, = dividers
    return {'divider_pt': list(rule), 'anchor_lines_pt': left, 'description_lines_pt': right,
            'quantity_header_pt': count_header}


def _split_specification_row(page, blocks, anchor, following, *, headers, scope, scale, native_layout=None):
    """Reconstruct a split row only when the geometry separates its columns."""
    anchor_raw = str(blocks[anchor['i']]['text'])
    anchor_lines = [(m.group().strip(), m.start(), m.end())
                    for m in re.finditer(r'[^\r\n]+', anchor_raw) if m.group().strip()]
    if len(anchor_lines) < 2 or not re.fullmatch(r'[1-9]\d*', anchor_lines[0][0]):
        return None
    descriptions = []
    for record in following:
        raw = str(blocks[record['i']]['text'])
        lines = [(m.group().strip(), m.start(), m.end())
                 for m in re.finditer(r'[^\r\n]+', raw) if m.group().strip()]
        units = [i for i, line in enumerate(lines) if line[0].casefold() in _UNITS]
        if len(units) == 1:
            u = units[0]
            tail = lines[u + 1:]
            valid_tail = (u >= 1 and len(tail) in (2, 3) and _NUMBER.fullmatch(tail[0][0])
                          and re.fullmatch(r'\d{4,}\*?', tail[-1][0])
                          and (len(tail) == 2 or re.fullmatch(r'(?:-|\d+(?:[.,]\d+)?(?:\s*кг/м)?)', tail[1][0])))
            if valid_tail and all(re.search(r'[А-Яа-яA-Za-z]', line[0]) for line in lines[:u]):
                descriptions.append((record, lines, u, tail))
    if len(descriptions) != 1:
        return None
    description_record, description_lines, unit_index, tail = descriptions[0]
    mark_records = [anchor, *[r for r in following if r['i'] < description_record['i']]]
    overlap = (description_record['b'][0] <= max(r['b'][2] for r in mark_records)
            or any(min(r['b'][3], description_record['b'][3]) <= max(r['b'][1], description_record['b'][1])
                   or r['b'][2] >= description_record['b'][0] for r in mark_records))
    proof = None
    if overlap:
        if (native_layout is None or len(mark_records) != 1 or description_record['i'] != anchor['i']+1
                or not (layout := native_layout(page['page']))):
            return None
        proof = _overlap_split(blocks, anchor, anchor_lines, description_record, description_lines, unit_index, headers, layout)
        if proof is None:
            return None
    mark_lines = [(anchor['i'], line) for line in anchor_lines[1:]]
    for record in mark_records[1:]:
        raw = str(blocks[record['i']]['text'])
        lines = [(m.group().strip(), m.start(), m.end())
                 for m in re.finditer(r'[^\r\n]+', raw) if m.group().strip()]
        if not lines or not all(re.search(r'[А-Яа-яA-Za-z]', line[0]) for line in lines):
            return None
        mark_lines.extend((record['i'], line) for line in lines)
    if not mark_lines:
        return None
    if proof:
        mark_lines.append((description_record['i'], description_lines[0]))
    name_lines = description_lines[int(proof is not None):unit_index]
    mark_raw = ' '.join(line[0] for _, line in mark_lines)
    description_raw = ' '.join(line[0] for line in name_lines)
    quantity = Decimal(tail[0][0].replace(',', '.'))
    unit = description_lines[unit_index][0]
    piece = unit.casefold() in {'шт', 'шт.', 'компл', 'компл.'}
    readable = quantity > 0 and (not piece or quantity == quantity.to_integral_value())
    source_records = sorted({r['i']: r for r in mark_records + [description_record]}.values(), key=lambda r: r['i'])
    def span(block_index, line):
        return {'native_block_index': block_index, 'offsets': [line[1], line[2]]}
    proof_spans = {
        'position': [span(anchor['i'], anchor_lines[0])],
        'mark': [span(block_index, line) for block_index, line in mark_lines],
        'description': [span(description_record['i'], line) for line in name_lines],
        'unit': [span(description_record['i'], description_lines[unit_index])],
        'quantity': [span(description_record['i'], tail[0])],
    }
    source_blocks = [{'native_block_index': r['i'], 'raw_text': str(blocks[r['i']]['text']),
                      'bbox_pt': list(blocks[r['i']]['bbox_pt'])} for r in source_records]
    bbox_pt = [min(b['bbox_pt'][0] for b in source_blocks), min(b['bbox_pt'][1] for b in source_blocks),
               max(b['bbox_pt'][2] for b in source_blocks), max(b['bbox_pt'][3] for b in source_blocks)]
    bbox_px = [min(r['b'][0] for r in source_records), min(r['b'][1] for r in source_records),
               max(r['b'][2] for r in source_records), max(r['b'][3] for r in source_records)]
    evidence_block = description_record['i']
    return {
        'page': page['page'], 'position_raw': anchor_lines[0][0], 'mark_raw': mark_raw,
        'description_raw': description_raw, 'unit_raw': unit, 'quantity_raw': tail[0][0],
        'raw_text': '\n'.join(str(blocks[r['i']]['text']).rstrip('\r\n') for r in source_records),
        'block_indices': [], 'native_block_indices': [r['i'] for r in source_records],
        'header_block_indices': [], 'native_header_block_indices': headers,
        'evidence_source': 'native_text', 'source_blocks': source_blocks,
        'bbox_pt': bbox_pt, 'bbox_px': bbox_px,
        'coordinate_transform': {'from': 'pt', 'to': 'px', 'scale': scale},
        'composite_proof': {'kind': 'native_specification_split_blocks', 'source_text_spans': proof_spans,
                            **({'native_word_geometry': proof} if proof else {})},
        'quantity_evidence': [{'raw_text': tail[0][0], 'block_index': None,
                               'native_block_index': evidence_block,
                               'source_text_offsets': [tail[0][1], tail[0][2]],
                               'header_block_indices': [], 'native_header_block_indices': headers,
                               'category_raw': None}],
        'scope': scope, 'parent_reference': None, 'item_kind': 'specification_row',
        'status': 'readable' if readable else 'ambiguous', 'visual_corrections': [],
    }


def native_specification_rows(page, blocks, records, title, scale, *, visual_corrections=(), document_sha256=None,
                              native_layout=None):
    """Return None for unsupported layouts; offsets refer to original blocks."""
    if not re.search('спецификац', title['t'], re.I):
        return None
    # This supported layout is horizontal, with one composite left header and
    # separate quantity/mass/note headings. Rotated/other layouts remain review.
    height = title['b'][3] - title['b'][1]
    near = [r for r in records if title['b'][3] <= r['b'][1] < title['b'][3] + 4 * height]
    heads = [r for r in near if 'Обозначение' in r['t'] and 'Наименование' in r['t']]
    if len(heads) != 1:
        return None
    head = heads[0]
    band = [r for r in near if r['b'][0] >= head['b'][0] and
            min(r['b'][3], head['b'][3]) > max(r['b'][1], head['b'][1])]
    compact = ''.join(re.sub(r'\s+', '', r['t']).casefold() for r in sorted(band, key=lambda r: (r['b'][0], r['b'][1])))
    if compact != 'позобозначениенаименованиеед.изм.кол-вомассаед.кгпримечание':
        return None
    top = max(r['b'][3] for r in band)
    left, right = min(r['b'][0] for r in band), max(r['b'][2] for r in band)
    bottom = min((r['b'][1] for r in records if r['b'][1] > top and
                  re.match(r'(?:\*\s*-|Примечани[ея]\s*:|Таблица\s+\d)', r['t'], re.I)), default=math.inf)
    scope = 'support_type' if any(re.search(r'даны\s+материалы\s+для\s+стойки', r['t'], re.I) for r in records) else 'project_total'
    rows, issues = [], []
    headers = [r['i'] for r in band]
    table_records = [r for r in records if top <= r['b'][1] < bottom and left <= r['x'] <= right]
    position_records = []
    for record in table_records:
        raw = str(blocks[record['i']]['text'])
        lines = [(m.group().strip(), m.start(), m.end()) for m in re.finditer(r'[^\r\n]+', raw) if m.group().strip()]
        if (record['b'][0] <= left + 2 * height and lines
                and re.fullmatch(r'[1-9]\d*', lines[0][0])):
            position_records.append((record, lines))
    split_rows, split_members, split_start = {}, set(), {}
    for index, (anchor, anchor_lines) in enumerate(position_records):
        if any(line[0].casefold() in _UNITS for line in anchor_lines):
            continue
        next_position = position_records[index + 1][0]['i'] if index + 1 < len(position_records) else math.inf
        following = sorted((r for r in table_records if anchor['i'] < r['i'] < next_position),
                           key=lambda r: r['i'])
        correction = next((c for c in visual_corrections if isinstance(c, dict)
                          and c.get('document_sha256') == document_sha256
                          and c.get('field_key') == 'logical_table.native_specification_split'
                          and c.get('page') == page['page']
                          and isinstance(c.get('native_block_indices'), list) and c['native_block_indices']
                          and c['native_block_indices'][0] == anchor['i']), None)
        candidate = (_corrected_split_specification_row(
            page, blocks, anchor, following, headers=headers, scope=scope, scale=scale,
            correction=correction, document_sha256=document_sha256) if correction else None)
        if candidate is None:
            candidate = _split_specification_row(page, blocks, anchor, following,
                                                 headers=headers, scope=scope, scale=scale, native_layout=native_layout)
        if candidate is None:
            continue
        members = set(candidate['native_block_indices'])
        first = min((r for r in table_records if r['i'] in members), key=lambda r: (r['b'][1], r['b'][0], r['i']))
        split_rows[first['i']] = candidate
        split_members.update(members)
        split_start.update({block_index: first['i'] for block_index in members})
    for record in sorted(records, key=lambda r: (r['b'][1], r['b'][0])):
        if record['i'] in split_members:
            if split_start[record['i']] == record['i']:
                rows.append(split_rows[record['i']])
            continue
        if not (top <= record['b'][1] < bottom and left <= record['x'] <= right):
            continue
        raw = str(blocks[record['i']]['text'])
        source_block = {'native_block_index': record['i'], 'raw_text': raw,
                        'bbox_pt': list(blocks[record['i']]['bbox_pt'])}
        lines = [(m.group().strip(), m.start(), m.end()) for m in re.finditer(r'[^\r\n]+', raw) if m.group().strip()]
        units = [i for i, line in enumerate(lines) if line[0].casefold() in _UNITS]
        valid = len(lines) >= 6 and re.fullmatch(r'[1-9]\d*', lines[0][0]) and len(units) == 1
        u, tail = 0, []
        if valid:
            u = units[0]
            tail = lines[u + 1:]
            valid = (u >= 3 and len(tail) in (2, 3) and _NUMBER.fullmatch(tail[0][0])
                     and re.fullmatch(r'\d{4,}\*?', tail[-1][0])
                     and (len(tail) == 2 or re.fullmatch(r'(?:-|\d+(?:[.,]\d+)?(?:\s*кг/м)?)', tail[1][0]))
                     and re.search(r'[А-Яа-яA-Za-z]', lines[1][0])
                     and any(re.search(r'[А-Яа-яA-Za-z]', line[0]) for line in lines[2:u])
                     # A punctuation-only continuation belongs to the existing
                     # description span; it is not a new mark or numeric field.
                     and all(not _NUMBER.fullmatch(line[0]) and
                             (re.search(r'[А-Яа-яA-Za-z]', line[0]) or
                              re.fullmatch(r'[;,.:()]+', line[0])) for line in lines[2:u]))
        if not valid:
            issues.append({'code': 'unparsed_table_position', 'page': page['page'], 'evidence_source': 'native_text',
                           'block_indices': [], 'native_block_indices': [record['i']],
                           'raw_text': raw, 'source_blocks': [source_block]})
            continue
        quantity = Decimal(tail[0][0].replace(',', '.'))
        piece = lines[u][0].casefold() in {'шт', 'шт.', 'компл', 'компл.'}
        readable = quantity > 0 and (not piece or quantity == quantity.to_integral_value())
        offsets = {'position': [lines[0][1], lines[0][2]], 'mark': [lines[1][1], lines[1][2]],
                   'description': [lines[2][1], lines[u-1][2]], 'unit': [lines[u][1], lines[u][2]],
                   'quantity': [tail[0][1], tail[0][2]]}
        rows.append({'page': page['page'], 'position_raw': lines[0][0], 'mark_raw': lines[1][0],
                     'description_raw': ' '.join(line[0] for line in lines[2:u]),
                     'unit_raw': lines[u][0], 'quantity_raw': tail[0][0], 'raw_text': raw,
                     'block_indices': [], 'native_block_indices': [record['i']],
                     'header_block_indices': [], 'native_header_block_indices': headers,
                     'evidence_source': 'native_text', 'source_blocks': [source_block],
                     'bbox_pt': source_block['bbox_pt'], 'bbox_px': list(record['b']),
                     'coordinate_transform': {'from': 'pt', 'to': 'px', 'scale': scale},
                     'composite_proof': {'kind': 'native_specification_block_lines', 'source_text_offsets': offsets},
                     'quantity_evidence': [{'raw_text': tail[0][0], 'block_index': None,
                                            'native_block_index': record['i'], 'source_text_offsets': offsets['quantity'],
                                            'header_block_indices': [], 'native_header_block_indices': headers,
                                            'category_raw': None}],
                     'scope': scope, 'parent_reference': None, 'item_kind': 'specification_row',
                     'status': 'readable' if readable else 'ambiguous', 'visual_corrections': []})
        if not readable:
            issues.append({'code': 'logical_row_review_required', 'page': page['page'],
                           'block_indices': [], 'native_block_indices': [record['i']]})
    return {'rows': rows, 'issues': issues}
