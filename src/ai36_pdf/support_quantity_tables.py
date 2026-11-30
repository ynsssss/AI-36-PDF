"""Prove per-support quantity cells from the PDF word grid; never allocate.

The saved preparation merges a whole table row into one native text block, so
"Количество на опору" columns I..IV lose the owner of each number. The PDF word
layer still carries every cell box, so this module rebuilds the table from
geometry that is checked against the same page's native blocks.

Nothing here distributes a quantity across supports, invents a support entity,
or treats a mass/unit column as a count. A quantity keeps the literal header
label of its column (``parent_variant``) until a caller supplies an explicit,
source-proven variant -> entity_id map.
"""
from __future__ import annotations

import hashlib
import re
import statistics
from decimal import Decimal, InvalidOperation
from pathlib import Path
from .source_locator import source_path

_TITLE = re.compile(r'спецификац', re.I)
_VARIANT_LABEL = re.compile(r'^(?:I{1,3}|IV|V|VI{0,3})$')
_QUANTITY_HEADER = ('количество', 'кол-во', 'кол.')
_POSITION_HEADER = re.compile(r'^(?:поз\.?|№\s*п/?п\.?)$', re.I)
_DESIGNATION_HEADER = re.compile(r'^(?:обозначение|марка)$', re.I)
_NAME_HEADER = re.compile(r'^наименование$', re.I)
_MASS_HEADER = re.compile(r'^(?:масса|масса,?|кг\.?)$', re.I)
_UNIT_SUFFIX = re.compile(
    r'^(?P<number>\d+(?:[.,]\d+)?)\s*(?P<unit>м2|м²|м3|м³|мм|см|км|м|шт\.?|компл\.?|кг|т|упак\.?)?'
    r'(?P<note>\([^)]*\)\*?|\*)?$', re.I)
_MASS_CELL = re.compile(r'^\d+(?:[.,]\d+)?$')
_PIECE_UNITS = {'шт', 'компл'}


def _text(value):
    return ' '.join(str(value or '').split())


def _box(word):
    return [float(value) for value in word['bbox_pt']]


def _height(words):
    heights = [box[3] - box[1] for word in words for box in [_box(word)]]
    return statistics.median(heights) if heights else 0.0


def _source_words(extracted, page):
    """Read the page word grid from the same PDF and verify its hash.

    Returns ``(words, error)``. A page without a verified source PDF keeps an
    explicit gap instead of a guessed cell owner.
    """
    document = extracted.get('document') or {}
    path, sha256 = source_path(document), document.get('sha256')
    if not path or not sha256:
        return None, 'pdf_path_unavailable'
    source = Path(path)
    if not source.is_file():
        return None, 'pdf_unavailable'
    if hashlib.sha256(source.read_bytes()).hexdigest() != sha256:
        return None, 'pdf_hash_mismatch'
    try:
        import pymupdf
    except ImportError:  # pragma: no cover - dependency is installed in the venv
        return None, 'pymupdf_unavailable'
    with pymupdf.open(source) as document_pdf:
        if not 1 <= page['page'] <= document_pdf.page_count:
            return None, 'page_out_of_range'
        pdf_page = document_pdf[page['page'] - 1]
        if pdf_page.rotation:
            return None, 'page_rotation_unsupported'
        words = [{'text': word[4], 'bbox_pt': [word[0], word[1], word[2], word[3]]}
                 for word in pdf_page.get_text('words') if word[4].strip()]
    return words, None


def _header(words, height):
    """Locate one "Количество на опору" header with typed variant columns."""
    ordered = sorted(words, key=lambda word: (_box(word)[1], _box(word)[0]))
    for index, word in enumerate(ordered):
        if _text(word['text']).casefold().rstrip('.') not in {
                value.rstrip('.') for value in _QUANTITY_HEADER}:
            continue
        base = _box(word)
        band, cursor = [word], base[2]
        for following in ordered[index + 1:]:
            box = _box(following)
            if (abs((box[1] + box[3]) / 2 - (base[1] + base[3]) / 2) > 0.5 * height
                    or box[0] < cursor - 0.4 * height or box[0] - cursor > 2 * height):
                break
            band.append(following)
            cursor = box[2]
        phrase = _text(' '.join(item['text'] for item in band)).casefold()
        if phrase not in {'количество на опору', 'кол-во на опору', 'кол. на опору'}:
            continue
        group = [min(_box(item)[0] for item in band), min(_box(item)[1] for item in band),
                 max(_box(item)[2] for item in band), max(_box(item)[3] for item in band)]
        variants = [item for item in ordered
                    if _VARIANT_LABEL.fullmatch(_text(item['text']))
                    and group[1] < _box(item)[1] < group[3] + 2.4 * height
                    and group[0] - 2 * height < (_box(item)[0] + _box(item)[2]) / 2 < group[2] + 2 * height]
        variants.sort(key=lambda item: _box(item)[0])
        if len(variants) < 2:
            continue
        top = min(_box(item)[1] for item in [*band, *variants])
        bottom = max(_box(item)[3] for item in [*band, *variants])
        headers = {'quantity': {'text': _text(' '.join(item['text'] for item in band)),
                                'bbox_pt': group, 'words': [item['text'] for item in band]}}
        for role, pattern in (('position', _POSITION_HEADER), ('designation', _DESIGNATION_HEADER),
                              ('name', _NAME_HEADER), ('mass', _MASS_HEADER)):
            matches = [item for item in ordered if pattern.fullmatch(_text(item['text']))
                       and top - 3 * height < _box(item)[1] < bottom + 3 * height]
            if matches:
                matches.sort(key=lambda item: abs(_box(item)[0] - group[0]))
                headers[role] = {'text': _text(matches[0]['text']), 'bbox_pt': _box(matches[0])}
        titles = [item for item in ordered if _TITLE.search(_text(item['text']))
                  and _box(item)[3] <= top and top - _box(item)[3] < 8 * height]
        if 'position' not in headers or 'designation' not in headers or 'name' not in headers or not titles:
            continue
        return {'headers': headers, 'variants': variants, 'title': max(titles, key=lambda item: _box(item)[1]),
                'top': top, 'bottom': bottom}
    return None


def _columns(header, height):
    """Derive ordered, non-overlapping x ranges from the header word boxes."""
    headers = header['headers']
    variants = header['variants']
    centers = [( _box(item)[0] + _box(item)[2]) / 2 for item in variants]
    steps = [right - left for left, right in zip(centers, centers[1:])]
    step = min(steps) if steps else 2 * height
    position = headers['position']['bbox_pt']
    designation = headers['designation']['bbox_pt']
    columns, left = [], position[0] - 0.45 * height
    for role in ('position', 'designation', 'name'):
        if role == 'position':
            right = position[2] + 0.45 * height
        elif role == 'designation':
            right = designation[2] + 0.45 * height
        else:
            right = (centers[0] - step / 2) if len(centers) > 1 else None
        if right is None or right <= left:
            return None
        columns.append({'role': role, 'left': left, 'right': right,
                        'header': headers[role]})
        left = right
    for index, center in enumerate(centers):
        right = center + step / 2
        columns.append({'role': 'variant', 'label': _text(variants[index]['text']),
                        'left': left, 'right': right, 'center': center,
                        'header': {'text': _text(variants[index]['text']),
                                   'bbox_pt': _box(variants[index])}})
        left = right
    if 'mass' in headers:
        mass = headers['mass']['bbox_pt']
        left = min(left, (mass[0] + mass[2]) / 2 - step / 2)
        columns.append({'role': 'mass', 'left': left, 'right': max(mass[2] + step, left + step),
                        'header': headers['mass']})
    return columns


def _native_block_indices(page, words):
    """Map word centres back to the saved native blocks; never guess a block."""
    blocks = ((page.get('native_text') or {}).get('blocks') or [])
    boxes = []
    for index, block in enumerate(blocks):
        box = block.get('bbox_pt')
        if isinstance(box, (list, tuple)) and len(box) == 4:
            boxes.append((index, [float(value) for value in box]))
    indices, missing = [], 0
    for word in words:
        box = _box(word)
        centre = ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)
        hits = [index for index, block in boxes
                if block[0] - 1 <= centre[0] <= block[2] + 1 and block[1] - 1 <= centre[1] <= block[3] + 1]
        indices.extend(hits)
        missing += 0 if hits else 1
    return sorted(set(indices)), missing


def _scale(page):
    dpi = (page.get('render') or {}).get('dpi')
    return (dpi / 72) if isinstance(dpi, (int, float)) and dpi > 0 else None


def _px(box_pt, scale):
    return [round(value * scale, 2) for value in box_pt] if scale else None


def _assign(words, columns):
    cells, outside = {column['role'] + (':' + column['label'] if column['role'] == 'variant' else ''): []
                      for column in columns}, []
    for word in words:
        box = _box(word)
        centre = (box[0] + box[2]) / 2
        column = next((item for item in columns if item['left'] <= centre < item['right']), None)
        if column is None:
            outside.append(word)
            continue
        key = column['role'] + (':' + column['label'] if column['role'] == 'variant' else '')
        cells[key].append((word, column))
    return cells, outside


def _quantity(cell):
    if not cell:
        return {'raw': None, 'value': None, 'unit': None, 'note': None, 'status': 'empty'}
    match = _UNIT_SUFFIX.fullmatch(_text(cell))
    if not match:
        return {'raw': _text(cell), 'value': None, 'unit': None, 'note': None, 'status': 'unparsed'}
    try:
        value = Decimal(match['number'].replace(',', '.'))
    except InvalidOperation:  # pragma: no cover - regex already constrains the form
        return {'raw': _text(cell), 'value': None, 'unit': None, 'note': None, 'status': 'unparsed'}
    note = match['note']
    unit = match['unit']
    # "7(+1)*" keeps a spare-count note; the number alone is not the quantity.
    if note is not None:
        return {'raw': _text(cell), 'value': None, 'unit': unit, 'note': note,
                'status': 'review_required'}
    status = 'readable' if value > 0 else 'review_required'
    return {'raw': _text(cell), 'value': float(value), 'unit': unit, 'note': None, 'status': status}


def _reading_order(words, height):
    """Read cell words line by line; a raised wrap fragment stays on its line."""
    lines, current, centre = [], [], 0.0
    for word in sorted(words, key=lambda item: (_box(item)[1] + _box(item)[3]) / 2):
        value = (_box(word)[1] + _box(word)[3]) / 2
        if current and value - centre > 0.7 * height:
            lines.append(current)
            current = []
        if not current:
            centre = value
        current.append(word)
    if current:
        lines.append(current)
    return [word for line in lines for word in sorted(line, key=lambda item: _box(item)[0])]


def _table_on_page(extracted, page, words, *, table_index):
    height = _height(words)
    if not height:
        return {'tables': [], 'rows': [], 'issues': [{'code': 'no_word_grid', 'page': page['page']}]}
    header = _header(words, height)
    if header is None:
        return {'tables': [], 'rows': [], 'issues': []}
    columns = _columns(header, height)
    if columns is None:
        return {'tables': [], 'rows': [],
                'issues': [{'code': 'quantity_columns_unaligned', 'page': page['page']}]}
    scale = _scale(page)
    position = next(column for column in columns if column['role'] == 'position')
    ordered = sorted(words, key=lambda word: (_box(word)[1], _box(word)[0]))
    bottom_limit = min((_box(word)[1] for word in ordered
                        if _box(word)[1] > header['bottom']
                        and re.search(r'примечан|таблиц|форм|лист', _text(word['text']), re.I)),
                       default=header['bottom'] + 4 * height)
    # A drawing digit above the header must not open a phantom table row.
    anchors = [word for word in ordered
               if position['left'] <= (_box(word)[0] + _box(word)[2]) / 2 < position['right']
               and header['bottom'] - 0.3 * height <= _box(word)[1] <= bottom_limit
               and re.fullmatch(r'[1-9]\d*', _text(word['text']))]
    if not anchors:
        return {'tables': [], 'rows': [],
                'issues': [{'code': 'quantity_row_anchor_missing', 'page': page['page']}]}
    rows, issues = [], []
    for number, anchor in enumerate(anchors):
        start = _box(anchor)[1] - 0.4 * height
        end = _box(anchors[number + 1])[1] - 0.4 * height if number + 1 < len(anchors) else min(
            _box(anchor)[3] + 1.8 * height, bottom_limit)
        band = [word for word in ordered
                if start <= (_box(word)[1] + _box(word)[3]) / 2 < end
                and _box(word)[0] >= columns[0]['left'] and _box(word)[0] < columns[-1]['right']]
        cells, outside = _assign(band, columns)
        composed = {}
        for key, members in cells.items():
            words_in_cell = _reading_order([item[0] for item in members], height)
            composed[key] = {'raw': _text(' '.join(word['text'] for word in words_in_cell)),
                             'words': words_in_cell}
        if outside:
            issues.append({'code': 'cell_outside_columns', 'page': page['page'],
                           'row_position': _text(anchor['text']),
                           'raw_text': _text(' '.join(word['text'] for word in outside)),
                           'words': outside})
        variants = {}
        for column in columns:
            if column['role'] != 'variant':
                continue
            cell = composed.get('variant:' + column['label'], {'raw': '', 'words': []})
            parsed = _quantity(cell['raw'])
            variants[column['label']] = {**parsed, 'bbox_pt': (_box(cell['words'][0]) if cell['words'] else None),
                                         'header_bbox_pt': column['header']['bbox_pt'],
                                         'block_indices': []}
            if parsed['status'] == 'unparsed':
                issues.append({'code': 'quantity_cell_unparsed', 'page': page['page'],
                               'row_position': _text(anchor['text']), 'variant': column['label'],
                               'raw_text': parsed['raw']})
        source_words = [word for cell in composed.values() for word in cell['words']]
        block_indices, missing = _native_block_indices(page, source_words)
        if missing:
            issues.append({'code': 'word_outside_native_block', 'page': page['page'],
                           'row_position': _text(anchor['text']), 'missing_words': missing})
        row = {
            'page': page['page'], 'table_id': f'{table_index}:{page["page"]}',
            'position_raw': _text(anchor['text']),
            'designation_raw': composed.get('designation', {}).get('raw') or None,
            'description_raw': composed.get('name', {}).get('raw') or None,
            'mass_raw': composed.get('mass', {}).get('raw') or None,
            'variants': variants,
            'bbox_pt': [min(_box(word)[0] for word in source_words or [anchor]),
                        min(_box(word)[1] for word in source_words or [anchor]),
                        max(_box(word)[2] for word in source_words or [anchor]),
                        max(_box(word)[3] for word in source_words or [anchor])],
            'native_block_indices': block_indices,
            'status': 'verified_source' if not missing else 'unverified_source',
        }
        row['bbox_px'] = _px(row['bbox_pt'], scale)
        rows.append(row)
    table = {
        'table_id': f'{table_index}:{page["page"]}',
        'page': page['page'],
        'title': {'text': _text(header['title']['text']), 'bbox_pt': _box(header['title'])},
        'headers': {role: value for role, value in header['headers'].items()},
        'variant_columns': [{'label': column['label'], 'left': column['left'],
                             'right': column['right'], 'center': column['center'],
                             'header_bbox_pt': column['header']['bbox_pt']}
                            for column in columns if column['role'] == 'variant'],
        'columns': [{'role': column['role'], 'label': column.get('label'),
                     'left': column['left'], 'right': column['right']} for column in columns],
        'bbox_pt': [min(column['left'] for column in columns),
                    header['top'] - 0.5 * height,
                    max(column['right'] for column in columns),
                    max([row['bbox_pt'][3] for row in rows] or [header['bottom']])],
        'coordinate_transform': {'from': 'pt', 'to': 'px', 'scale': scale} if scale else None,
        'rows': rows,
    }
    table['bbox_px'] = _px(table['bbox_pt'], scale)
    return {'tables': [table], 'rows': rows, 'issues': issues}


def collect_support_quantity_tables(extracted, *, words_reader=None, pages=None):
    """Return proven per-support quantity tables, flat rows and open issues.

    ``words_reader(extracted, page) -> (words, error)`` may replace the PDF
    reader for saved evidence tests. Rows are review evidence: they carry the
    header label and both cell/header boxes, not a support entity id.
    """
    tables, rows, issues = [], [], []
    reader = words_reader or _source_words
    for page in (extracted.get('pages') or []):
        if pages is not None and page['page'] not in pages:
            continue
        if not ((page.get('native_text') or {}).get('blocks')):
            continue
        words, error = reader(extracted, page)
        if error:
            issues.append({'code': error, 'page': page['page'],
                           'message': 'quantity table not read without the verified PDF word grid'})
            continue
        result = _table_on_page(extracted, page, words, table_index=len(tables))
        tables.extend(result['tables'])
        rows.extend(result['rows'])
        issues.extend(result['issues'])
    return {'tables': tables, 'rows': rows, 'issues': issues}


def support_quantity_rows(extracted, *, words_reader=None, pages=None):
    """Flatten each proven table cell into one review row per variant."""
    flat = []
    collected = collect_support_quantity_tables(extracted, words_reader=words_reader, pages=pages)
    for table in collected['tables']:
        for row in table['rows']:
            for label, cell in row['variants'].items():
                if cell['status'] == 'empty':
                    continue
                flat.append({
                    'page': row['page'], 'table_id': table['table_id'],
                    'item_kind': 'support_quantity_row', 'scope': 'support_type',
                    'parent_variant': label,
                    'parent_variant_header': {'text': label, 'bbox_pt': cell['header_bbox_pt']},
                    'position_raw': row['position_raw'],
                    'mark_raw': row['designation_raw'],
                    'description_raw': row['description_raw'],
                    'unit_raw': cell['unit'], 'quantity_raw': cell['raw'],
                    'quantity_value': cell['value'], 'quantity_note': cell['note'],
                    'mass_raw': row['mass_raw'],
                    'cell_bbox_pt': cell['bbox_pt'],
                    'evidence_source': 'native_text',
                    'block_indices': [], 'native_block_indices': row['native_block_indices'],
                    'bbox_pt': row['bbox_pt'], 'bbox_px': row['bbox_px'],
                    'status': cell['status'] if row['status'] == 'verified_source' else row['status'],
                    'composite_proof': {'kind': 'pdf_word_cells',
                                        'header_word_bbox_pt': cell['header_bbox_pt'],
                                        'cell_word_bbox_pt': cell['bbox_pt']},
                    'parent_reference': None,
                })
    return flat


def _provenance(extracted, row, scale, unit_basis='cell_unit'):
    from .contracts import Provenance
    return Provenance(
        extracted['document']['sha256'], row['page'], row['cell_bbox_pt'],
        'direct_text', 'pymupdf.words',
        {'rule_id': 'material.support_quantity_per_column.v1',
         'table_id': row['table_id'], 'parent_variant': row['parent_variant'],
         'mark_raw': row['mark_raw'], 'quantity_raw': row['quantity_raw'],
         'unit_basis': unit_basis,
         'header_bbox_pt': row['parent_variant_header']['bbox_pt']},
        int(round(scale * 72)) if scale else None)


def apply_support_quantity_materials(extracted, facts, bindings, review, profile, *,
                                     variant_parents, pages=None, words_reader=None):
    """Add per-support mark/quantity items only for a proven variant parent.

    ``variant_parents`` maps ``(page, variant_label)`` to a dict with an existing
    ``entity_id`` and the ``proof`` of that mapping. Anything else stays in
    ``review['support_quantity_bindings']`` as an explicit, unassigned record.
    """
    from .material_bindings import canonical_material_unit, positive_piece_count
    from .rules import resolve_fact_group
    from .structured_facts import _fact_from_group
    from .contracts import Candidate
    from .validation import require_valid

    rows = support_quantity_rows(extracted, words_reader=words_reader, pages=pages)
    sheet = review['sheet']
    sheet_profile = profile['sheets'][sheet]
    scale = _scale(next((page for page in extracted['pages'] if page['page'] == rows[0]['page']), {})) if rows else None
    entities = {entity for entity in (bindings.get('row_entities', {}).get(sheet) or {}).values()}
    other_columns = [column for column, header in sheet_profile['header_paths'].items()
                     if header.strip().casefold() == 'прочее']
    records, accepted = [], {}
    for row in rows:
        parent = variant_parents.get((row['page'], row['parent_variant']))
        record = {'page': row['page'], 'table_id': row['table_id'], 'parent_variant': row['parent_variant'],
                  'mark_raw': row['mark_raw'], 'quantity_raw': row['quantity_raw'],
                  'unit_raw': row['unit_raw'], 'evidence': row}
        records.append(record)
        if row['status'] != 'readable':
            record['status'] = 'quantity_review_required'; continue
        if not parent or parent.get('entity_id') not in entities or not parent.get('proof'):
            record['status'] = 'parent_variant_unproven'; continue
        # "Количество на опору" next to "Масса ед., кг" is a piece count even
        # without a unit word; that basis is written into the provenance.
        unit, basis = row['unit_raw'], 'cell_unit'
        if unit is None and row['mass_raw'] and _MASS_CELL.fullmatch(row['mass_raw']):
            unit, basis = 'шт', 'quantity_header_with_unit_mass'
        if canonical_material_unit(unit) not in _PIECE_UNITS:
            record['status'] = 'unit_not_a_piece_count'; continue
        if not positive_piece_count(row['quantity_value']):
            record['status'] = 'invalid_piece_count'; continue
        row['material_unit'], row['unit_basis'] = unit, basis
        accepted.setdefault(parent['entity_id'], []).append((row, parent))
    for entity, entries in accepted.items():
        payload = {'schema_version': '1.0.0', 'parent_entity_id': entity, 'items': []}
        prior = next((fact for fact in facts['facts'] if fact['entity_id'] == entity
                      and fact['field_key'] == 'support.other_materials' and fact['status'] == 'present'), None)
        if prior:
            payload = __import__('json').loads(prior['normalized_value'])
        proof = [__import__('json').loads(__import__('json').dumps(item)) for item in
                 (prior['provenance'] if prior else [])]
        for row, parent in entries:
            existing = [item for item in payload['items'] if item.get('mark_raw') == row['mark_raw']]
            if existing and (len(existing) != 1 or existing[0].get('quantity') != row['quantity_value']):
                row_status = 'quantity_conflict'
                review.setdefault('support_quantity_conflicts', []).append(
                    {'entity_id': entity, 'mark': row['mark_raw'], 'incoming': row['quantity_raw'],
                     'existing': [item.get('quantity') for item in existing],
                     'evidence': [row], 'proof': parent['proof']})
            elif existing:
                row_status = 'duplicate_confirmed'
            else:
                payload['items'].append({'mark_raw': row['mark_raw'], 'quantity': row['quantity_value'],
                                         'unit': row['material_unit'], 'category': None, 'status': 'resolved',
                                         'raw_labels': [row['description_raw'], row['quantity_raw']],
                                         'source_pages': [row['page']]})
                row_status = 'candidate_for_mapper'
            next(record for record in records if record['evidence'] is row)['status'] = row_status
            proof.append(_provenance(extracted, row, scale, row['unit_basis']).to_dict())
        value = __import__('json').dumps(payload, ensure_ascii=False, sort_keys=True)
        candidate = Candidate(value, value, None, 'materials', 'document_text',
                              tuple(_provenance(extracted, row, scale, row['unit_basis']) for row, _ in entries),
                              None, None)
        fact = _fact_from_group(resolve_fact_group(
            field_key='support.other_materials', entity_hint=entity, candidates=[candidate],
            rule_id='material.support_quantity_per_column.v1'))
        if prior:
            facts['facts'].remove(prior)
        facts['facts'].append(fact)
        if not prior:
            rows_for_entity = [number for number, value_entity in bindings['row_entities'][sheet].items()
                               if value_entity == entity]
            if len(other_columns) == 1 and rows_for_entity and \
                    f'{other_columns[0]}{rows_for_entity[0]}' in sheet_profile['allowed_write_cells']:
                bindings['bindings'].append({'fact_id': fact['fact_id'], 'entity_id': entity, 'sheet': sheet,
                                             'cell': f'{other_columns[0]}{rows_for_entity[0]}',
                                             'row': rows_for_entity[0], 'row_role': 'support',
                                             'semantic_header_path': sheet_profile['header_paths'][other_columns[0]]})
    review['support_quantity_bindings'] = records
    require_valid('structured_facts', facts)
    return facts, bindings, review
