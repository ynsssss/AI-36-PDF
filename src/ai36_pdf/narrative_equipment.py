"""Literal cabinet references in narrative paragraphs, with explicit parents only."""
from __future__ import annotations

import re

from .support_identity import SUPPORT_MENTION, support_number


_CABINET = re.compile(r'\bНКУ\s*[-–]\s*ЩУ\s*[-–]\s*\d+\s*[-–]\s*\d+[^\n]*?(?=\s*на\s+(?:концев|проектируем|существ|опор)|$)', re.I)
_PARENT = re.compile(r'\bна\s+((?:(?:концев\w*|проектируем\w*|существующ\w*)\s+)?опор\w*)\s*№\s*[-–]?\s*(\d+)\b', re.I)


def single_support_label(text):
    """Return one explicit singular support label, never a list/range prefix."""
    labels = list(SUPPORT_MENTION.finditer(text))
    if len(labels) != 1:
        return None
    label = labels[0]
    if not re.search(r'\bопор(?:а|е|у|ой)\s*$', text[:label.start()], re.I):
        return None
    # Lists/ranges can omit the label marker after their first number.
    if re.match(r'\s*(?:[-–—−/,;]|\.\.|и\b|или\b|по\b)\s*\d', text[label.end():], re.I):
        return None
    return support_number(label[0])


def extract_narrative_equipment(extracted):
    """Retain source strings and adjacent wrapped lines; singular is not qty=1."""
    items = []
    for page in extracted.get('pages', []):
        if page.get('ocr', {}).get('status') != 'success':
            continue
        blocks = page['ocr'].get('blocks', [])
        for index, block in enumerate(blocks):
            if not re.search(r'\bНКУ\s*[-–]\s*ЩУ', block.get('text', ''), re.I):
                continue
            text = block['text']
            if not re.search(r'монтаж|установ', text, re.I):
                continue
            indices = [index]
            box = list(block['bbox_px'])
            if index + 1 < len(blocks) and not _PARENT.search(text):
                following = blocks[index + 1]
                a, b = block['bbox_px'], following['bbox_px']
                height = max(a[3]-a[1], 1)
                if (a[1] < b[1] <= a[3] + 1.5*height and abs(a[0]-b[0]) <= 2*height
                        and re.match(r'(?:концев\w*\s+|проектируем\w*\s+|существующ\w*\s+)?опор', following['text'], re.I)):
                    text += ' ' + following['text']
                    indices.append(index + 1)
                    box = [min(a[0],b[0]), min(a[1],b[1]), max(a[2],b[2]), max(a[3],b[3])]
            parent = _PARENT.search(text)
            if parent and single_support_label(text) != parent[2]:
                parent = None
            mark = _CABINET.search(text)
            if mark is None:
                continue
            quantity = re.search(r'в\s+количестве\s+(\d+)\s*шт', text, re.I)
            items.append({'page':page['page'], 'block_indices':indices, 'bbox_px':box,
                          'raw_text':text, 'description_raw':text, 'mark_raw':mark[0].strip(),
                          'parent_reference':('support:existing:' if 'существ' in parent[1].lower() else 'support:plan:') + parent[2] if parent else None,
                          'quantity_raw':quantity[1] if quantity else None,
                          'unit_raw':'шт' if quantity else None, 'scope':'equipment',
                          'item_kind':'narrative_equipment',
                          'status':'parent_confirmed_quantity_unknown' if parent and not quantity else 'readable' if parent else 'parent_unknown'})
    return {'items':items, 'issues':[]}


def _cabinet_identity(value):
    model = re.search(r'(?<!\w)НКУ\s*[-–]\s*ЩУ\s*[-–]\s*(\d+)\s*[-–]\s*(\d+)(?![\w-])', value, re.I)
    size = re.search(r'(?<!\d)(\d+)\s*[xх×*]\s*(\d+)\s*[xх×*]\s*(\d+)(?!\d)', value, re.I)
    rating = re.search(r'(?<!\d)2\s*[ВB]\s*[АA]\s*(\d+)\s*[АA](?!\w)', value, re.I)
    protection = re.search(r'(?<!\w)[I1І][РP]\s*(\d+)(?!\d)', value, re.I)
    return (model[1], model[2], *size.groups(), rating[1], protection[1]) if model and size and rating and protection else None


def resolved_equipment_quantities(extracted, narrative_items, logical_rows):
    """Join a unique cabinet parent to a matching installation row, never allocate totals."""
    from collections import defaultdict
    from .visual_corrections import corrected_reading
    parents = defaultdict(set)
    for item in narrative_items:
        if item.get('parent_reference') and (identity := _cabinet_identity(item['mark_raw'])):
            parents[identity].add(item['parent_reference'])
    pages = {page['page']: page for page in extracted['pages']}
    result = defaultdict(list)
    for identity, entities in parents.items():
        if len(entities) != 1:
            continue
        matching = []
        corrections = []
        for row in logical_rows:
            if (row.get('status') not in {'readable', 'numeric_consensus_verified'}
                    or row.get('item_kind') != 'work_row'
                    or _cabinet_identity(row.get('description_raw') or '') != identity
                    or not re.search(r'монтаж\s+шкафа', row['description_raw'], re.I)
                    or not re.fullmatch(r'[1-9]\d*', row.get('quantity_raw') or '')):
                continue
            unit = row.get('unit_raw')
            if unit not in {'шт', 'шт.'}:
                page = pages[row['page']]
                verified = [correction for index in row['block_indices']
                            if (correction := corrected_reading(
                                extracted['document']['sha256'], page, page['ocr']['blocks'][index],
                                'equipment.cabinet_unit'))]
                if len(verified) != 1 or verified[0]['normalized_value'] != 'шт':
                    continue
                corrections.extend(verified)
            matching.append(row)
        if not matching or len({row['quantity_raw'] for row in matching}) != 1:
            continue
        entity = next(iter(entities))
        result[entity].append({'identity': identity, 'quantity': int(matching[0]['quantity_raw']),
                               'unit': 'шт', 'quantity_rows': matching, 'visual_corrections': corrections})
    return dict(result)

