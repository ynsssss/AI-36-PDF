"""Header-bound work schedules stored as one native text block."""
import re
from decimal import Decimal


_NUMBER = re.compile(r'\d+(?:[.,]\d+)?')
_QUANTITY = re.compile(r'(?:\d+(?:[.,]\d+)?(?:/\d+(?:[.,]\d+)?)?|-|—)')
_UNITS = {'шт', 'шт.', 'м', 'м.', 'м²', 'м2', 'м³', 'м3', 'км', 'компл', 'компл.', 'присоед'}


def native_work_stream(page, blocks, records, title, scale):
    """Parse only self-contained numbered bodies with quantity-before-unit headers.

    No neighbouring block continuation or individual object allocation is inferred.
    Offsets and geometry always address the original whole block.
    """
    if not re.fullmatch(r'ведомость\s+об[ъь]?[её]мов\s+работ', title['t'], re.I):
        return None
    candidates = []
    for record in records:
        raw = str(blocks[record['i']]['text'])
        lines = [(m.group().strip(), m.start(), m.end())
                 for m in re.finditer(r'[^\r\n]+', raw) if m.group().strip()]
        if len(lines) > 4 and [re.sub(r'\s+', '', line[0]).casefold() for line in lines[:4]] == [
                '№', 'наименование', 'кол.', 'ед.изм.примечание']:
            candidates.append((record, raw, lines))
    if len(candidates) != 1:
        return None
    record, raw, lines = candidates[0]
    # Never borrow a self-contained body on the other side of a neighbouring title.
    rotated = title['b'][3] - title['b'][1] > title['b'][2] - title['b'][0]
    depth = (lambda r: -r['x']) if rotated else (lambda r: r['y'])
    if depth(record) <= depth(title) or any(
            depth(title) < depth(other) < depth(record) and
            re.search(r'спецификац|ведомость\s+об[ъь]?[её]мов\s+работ', other['t'], re.I)
            for other in records if other['i'] not in {record['i'], title['i']}):
        return None
    rows, issues = [], []
    position = None
    start = None
    context = None
    cursor = 4
    while cursor < len(lines):
        value = lines[cursor][0]
        if (re.fullmatch(r'[1-9]\d*', value) and
                not (cursor + 1 < len(lines) and lines[cursor + 1][0].casefold() in _UNITS)):
            if start is not None:
                return None  # Incomplete prior position: do not guess segmentation.
            position = cursor
            start = cursor + 1
            context = None
            cursor += 1
            continue
        if position is None or start is None:
            cursor += 1  # Section caption preceding the first explicit position.
            continue
        if (cursor > start and value.casefold() in _UNITS and
                _QUANTITY.fullmatch(lines[cursor - 1][0])):
            end = cursor - 1
            if end <= start or not all(re.search(r'[А-Яа-яA-Za-z]', line[0]) for line in lines[start:end]):
                return None
            # A colon introduces a shared work heading, not part of each subitem.
            description_start = start
            if lines[start][0].endswith(':') and end - start > 1:
                context = lines[start][0]
                description_start += 1
            quantity = lines[end][0]
            number = Decimal(quantity.replace(',', '.')) if _NUMBER.fullmatch(quantity) else None
            readable = number is not None and number > 0 and (
                not value.casefold().startswith(('шт', 'компл')) or number == number.to_integral_value())
            offsets = {'position': list(lines[position][1:]),
                       'description': [lines[description_start][1], lines[end - 1][2]],
                       'quantity': list(lines[end][1:]), 'unit': list(lines[cursor][1:])}
            source = {'native_block_index': record['i'], 'raw_text': raw,
                      'bbox_pt': list(blocks[record['i']]['bbox_pt'])}
            rows.append({'page': page['page'], 'position_raw': lines[position][0],
                         'description_raw': ' '.join(line[0] for line in lines[description_start:end]),
                         'work_heading_raw': context, 'mark_raw': None,
                         'quantity_raw': quantity, 'unit_raw': value, 'raw_text': raw,
                         'block_indices': [], 'native_block_indices': [record['i']],
                         'header_block_indices': [], 'native_header_block_indices': [record['i']],
                         'evidence_source': 'native_text', 'source_blocks': [source],
                         'bbox_pt': source['bbox_pt'], 'bbox_px': list(record['b']),
                         'coordinate_transform': {'from': 'pt', 'to': 'px', 'scale': scale},
                         'composite_proof': {'kind': 'native_work_stream_lines', 'source_text_offsets': offsets},
                         'quantity_evidence': [{'raw_text': quantity, 'block_index': None,
                                               'native_block_index': record['i'],
                                               'source_text_offsets': offsets['quantity'],
                                               'header_block_indices': [], 'native_header_block_indices': [record['i']],
                                               'category_raw': None}],
                         'scope': 'project_total', 'parent_reference': None,
                         'status': 'readable' if readable else 'ambiguous',
                         'item_kind': 'work_row', 'visual_corrections': []})
            if not readable:
                issues.append({'code': 'logical_row_review_required', 'page': page['page'],
                               'block_indices': [], 'native_block_indices': [record['i']]})
            start = None
            cursor += 1
            if cursor < len(lines) and not re.fullmatch(r'[1-9]\d*', lines[cursor][0]):
                # Only explicitly marked subitems may inherit the last position.
                if lines[cursor][0].startswith('-'):
                    start = cursor
                else:
                    return None
            continue
        cursor += 1
    if start is not None or not rows:
        return None
    return {'rows': rows, 'issues': issues}
