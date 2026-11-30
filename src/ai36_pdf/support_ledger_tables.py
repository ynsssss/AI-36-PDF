"""Per-support marks and object counts from the «Сводная ведомость опор» table.

The consolidated support ledger is the one ведомость that names concrete
опоры in the source itself: every row enumerates support numbers («N опор»),
carries the support type mark («Тип опоры, лист типового проекта») and a
count («Кол.»). A row is proven only when its count equals the enumerated
entries, so each listed number denotes exactly one object of that mark.

Nothing is distributed or invented here: a mark is written only for a parent
entity whose own source-proven number appears in the row's enumeration, a
count is never divided across supports, and the «Количество на опору» I..IV
specification stays unbound because the source never states which опора has
which variant. The mark and the object count are written atomically: both
facts and both cells, or neither.
"""
from __future__ import annotations

import hashlib
import json
import re

from .contracts import Candidate, Provenance
from .rules import resolve_fact_group
from .structured_facts import _fact_from_group
from .support_identity import support_number
from .support_quantity_tables import (
    _box, _height, _native_block_indices, _px, _scale, _source_words, _text,
)
from .validation import require_valid

_TITLE_PHRASE = 'сводная ведомость опор'
_NUMBER_TOKEN = re.compile(r'^\d+[.,]?$')
_PURE_NUMBER = re.compile(r'^\d+$')
_RANGE_TOKEN = re.compile(r'^\d+\s*[-–—]\s*\d+$')
_COUNT_HEADER = re.compile(r'^кол\.?$', re.I)
_N_HEADER = re.compile(r'^[N№]$', re.I)
_OPOR_HEADER = re.compile(r'^опор:?$', re.I)
_NAME_HEADER = re.compile(r'^наименование$', re.I)
_TYPE_HEADER = re.compile(r'^тип,?$', re.I)
_TYPE_SECOND = re.compile(r'^опоры,?$', re.I)
_TYPE_REST = re.compile(r'^(?:лист|типового|проекта)$', re.I)
_FOOTER_FIRST = re.compile(r'^всего$', re.I)
_FOOTER_SECOND = re.compile(r'^опор:?', re.I)
_VEDOMOST_WORD = re.compile(r'ведомост', re.I)
_DESIGNATION_LINE = re.compile(r'^\s*(?:шифр|серия|см\.?)\b', re.I)
_GROUP_VOLTAGE = re.compile(r'\bвл[зи]?-?\s*(\d+(?:[.,]\d+)?)\s*кв\b', re.I)
_SHEET_VOLTAGE = re.compile(r'(\d+(?:[.,]\d+)?)(?:\s*[-/]\s*(\d+(?:[.,]\d+)?))?\s*кв', re.I)
_LEDGER_IDENTITY_RULE = 'table.support_ledger_identity.v1'
_LEDGER_MARK_RULE = 'table.support_ledger_per_support.v1'
_LEDGER_COUNT_FORMULA = 'table.support_ledger_object_count.v1'


def _lines(words, height):
    """Cluster words into reading lines by vertical centre."""
    lines = []
    for word in sorted(words, key=lambda item: (_box(item)[1] + _box(item)[3]) / 2):
        centre = (_box(word)[1] + _box(word)[3]) / 2
        if lines and abs(centre - lines[-1]['centre']) <= 0.55 * height:
            members = lines[-1]['words']
            lines[-1]['centre'] = (lines[-1]['centre'] * len(members) + centre) / (len(members) + 1)
            members.append(word)
        else:
            lines.append({'centre': centre, 'words': [word]})
    for line in lines:
        line['words'].sort(key=lambda item: _box(item)[0])
        line['top'] = min(_box(word)[1] for word in line['words'])
    return lines


def _titles(lines, height):
    found = []
    for line in lines:
        words = line['words']
        for index, word in enumerate(words):
            if _text(word['text']).casefold() != 'сводная' or index + 2 >= len(words):
                continue
            band = words[index:index + 3]
            if any(_box(band[i + 1])[0] - _box(band[i])[2] > 2 * height for i in range(2)):
                continue
            phrase = _text(' '.join(item['text'] for item in band)).casefold()
            if phrase != _TITLE_PHRASE:
                continue
            found.append({'text': phrase, 'bbox_pt': [
                min(_box(item)[0] for item in band), min(_box(item)[1] for item in band),
                max(_box(item)[2] for item in band), max(_box(item)[3] for item in band)]})
    return found


def _same_line(first, second, height):
    if first is None or second is None:
        return False
    a, b = _box(first), _box(second)
    return abs((a[1] + a[3]) / 2 - (b[1] + b[3]) / 2) <= 0.6 * height


def _header(below, height):
    """Locate the N опор / Тип / Наименование / Кол. header words under a title.

    Drawing notes on the same band can spell similar words far left of the
    table, so every role is pinned by x-order: N опор < Тип < Наименование <
    Кол., and the «лист типового проекта» words must sit between the «N опор»
    and «Наименование» headers.
    """
    n_words = [word for word in below if _N_HEADER.fullmatch(_text(word['text']))]
    opor_words = [word for word in below if _OPOR_HEADER.fullmatch(_text(word['text']))]
    count_words = [word for word in below if _COUNT_HEADER.fullmatch(_text(word['text']))]
    name_words = [word for word in below if _NAME_HEADER.fullmatch(_text(word['text']))]
    type_words = [word for word in below
                  if _TYPE_HEADER.fullmatch(_text(word['text'])) or _TYPE_SECOND.fullmatch(_text(word['text']))]
    pairs = [(n, o) for n in n_words for o in opor_words
             if _same_line(n, o, height) and _box(o)[0] >= _box(n)[2]
             and _box(o)[0] - _box(n)[2] <= 1.5 * height]
    if not pairs:
        return None
    n_word, opor_word = pairs[0]
    type_pairs = [(a, b) for a in type_words for b in type_words
                  if _TYPE_HEADER.fullmatch(_text(a['text'])) and _TYPE_SECOND.fullmatch(_text(b['text']))
                  and _same_line(a, b, height) and _box(b)[0] >= _box(a)[2]
                  and _box(b)[0] - _box(a)[2] <= 1.5 * height
                  and _box(a)[0] > _box(opor_word)[2]]
    if not type_pairs:
        return None
    type_word, type_second = type_pairs[0]
    names = [word for word in name_words if _box(word)[0] > _box(type_second)[2]]
    if not names:
        return None
    name_word = names[0]
    counts = [word for word in count_words if _box(word)[0] > _box(name_word)[2]]
    if not counts:
        return None
    count_word = counts[0]
    rest = [word for word in below if _TYPE_REST.fullmatch(_text(word['text']))
            and _box(opor_word)[2] < _box(word)[0] < _box(name_word)[0]]
    type_left = min([_box(word)[0] for word in [type_word, type_second, *rest]])
    bottom = max(_box(word)[3] for word in [n_word, opor_word, count_word, name_word,
                                            type_word, type_second, *rest])
    return {'n_opor': n_word, 'opora': opor_word, 'type': type_word,
            'type_second': type_second, 'name': name_word, 'count': count_word,
            'type_left': type_left, 'bottom': bottom}


def _n_opor_boundary(header):
    return (_box(header['opora'])[2] + header['type_left']) / 2


def _cell_boxes(words, scale):
    if not words:
        return None
    box = [min(_box(word)[0] for word in words), min(_box(word)[1] for word in words),
           max(_box(word)[2] for word in words), max(_box(word)[3] for word in words)]
    return {'bbox_pt': box, 'bbox_px': _px(box, scale)}


def _cluster_intervals(words, height):
    """Merge word boxes into x clusters separated by real column gaps.

    The merge window sits between the intra-column word gaps and the narrow
    name/count column gap; a document with different geometry fails the header
    sanity checks loudly instead of silently misassigning a cell.
    """
    intervals = []
    for word in sorted(words, key=lambda item: _box(item)[0]):
        box = _box(word)
        if intervals and box[0] - intervals[-1][1] <= 1.05 * height:
            intervals[-1][1] = max(intervals[-1][1], box[2])
        else:
            intervals.append([box[0], box[2]])
    return intervals


def _number_list(raw):
    """Parse the enumerated N опор cell; ranges stay literal, never expanded."""
    tokens = [token.strip() for token in raw.split(',') if token.strip()]
    numbers, ranges, unparsed = [], [], []
    for token in tokens:
        if _PURE_NUMBER.fullmatch(token):
            numbers.append(str(int(token)))
        elif _RANGE_TOKEN.fullmatch(token):
            ranges.append(token)
        else:
            unparsed.append(token)
    return numbers, ranges, unparsed


def _ledger_table(extracted, page, words, title, *, table_index):
    """Parse one «Сводная ведомость опор» from its title down to the footer."""
    height = _height(words)
    ordered = sorted(words, key=lambda item: (_box(item)[1] + _box(item)[3]) / 2)
    below = [word for word in ordered
             if (_box(word)[1] + _box(word)[3]) / 2 > title['bbox_pt'][3]
             and (_box(word)[1] + _box(word)[3]) / 2 <= title['bbox_pt'][3] + 5.5 * height]
    header = _header(below, height)
    if header is None:
        return {'table': None, 'issues': [{'code': 'ledger_header_unrecognized',
                                           'page': page['page'], 'title_bbox_pt': title['bbox_pt']}]}
    boundary = _n_opor_boundary(header)
    x_band = [_box(header['n_opor'])[0] - 3.5 * height, _box(header['count'])[2] + 3.5 * height]
    scale = _scale(page)
    body = [word for word in ordered
            if (_box(word)[1] + _box(word)[3]) / 2 > header['bottom']
            and x_band[0] <= (_box(word)[0] + _box(word)[2]) / 2 <= x_band[1]]
    lines = _lines(body, height)
    footer_line, body_limit = None, None
    for line in lines:
        texts = [_text(word['text']) for word in line['words']]
        if any(_VEDOMOST_WORD.search(text) for text in texts):
            body_limit = line['top'] - 0.5 * height
            break
        if (any(_FOOTER_FIRST.fullmatch(text) for text in texts)
                and any(_FOOTER_SECOND.fullmatch(text) for text in texts)):
            footer_line = line
            body_limit = line['top'] - 0.5 * height
            break
    if body_limit is None:
        body_limit = (lines[-1]['top'] + 4 * height) if lines else header['bottom']
    body = [word for word in body if (_box(word)[1] + _box(word)[3]) / 2 < body_limit]
    lines = _lines(body, height)

    def n_cell(line):
        return [word for word in line['words']
                if (_box(word)[0] + _box(word)[2]) / 2 < boundary]

    anchors = [line for line in lines
               if n_cell(line) and all(_NUMBER_TOKEN.fullmatch(_text(word['text']))
                                       for word in n_cell(line))]
    pre_issues = []
    for line in lines:
        cell = n_cell(line)
        if not cell or line in anchors:
            continue
        if any(re.search(r'\d', _text(word['text'])) for word in cell):
            pre_issues.append({'code': 'ledger_n_opor_line_skipped', 'page': page['page'],
                               'raw_text': _text(' '.join(word['text'] for word in cell)),
                               'reason': 'enumeration cell is not a plain number list'})
    if not anchors:
        return {'table': None, 'issues': [{'code': 'ledger_rows_unrecognized',
                                           'page': page['page'], 'title_bbox_pt': title['bbox_pt']}]}
    group_lines = [line for line in lines if line['top'] < anchors[0]['centre'] - 2.2 * height]
    group_raw = _text(' '.join(word['text'] for line in group_lines for word in line['words']))
    row_bands = []
    for index, anchor in enumerate(anchors):
        top = anchor['centre'] - 2.2 * height
        bottom = (anchors[index + 1]['centre'] - 2.2 * height
                  if index + 1 < len(anchors) else body_limit)
        row_bands.append((top, bottom))
    band_words = [[word for word in body if top <= (_box(word)[1] + _box(word)[3]) / 2 < bottom]
                  for top, bottom in row_bands]
    band_all = [word for words in band_words for word in words]
    intervals = _cluster_intervals(band_all, height)
    if len(intervals) != 4:
        return {'table': None, 'issues': [*pre_issues,
                                          {'code': 'ledger_columns_unaligned',
                                           'page': page['page'], 'title_bbox_pt': title['bbox_pt'],
                                           'x_intervals': intervals}]}
    roles = {}
    for role in ('n_opor', 'type', 'name', 'count'):
        centre = (_box(header[role])[0] + _box(header[role])[2]) / 2
        hits = [index for index, (left, right) in enumerate(intervals) if left <= centre <= right]
        if len(hits) != 1:
            return {'table': None, 'issues': [*pre_issues,
                                              {'code': 'ledger_columns_unaligned',
                                               'page': page['page'], 'role': role}]}
        roles[role] = hits[0]
    if len(set(roles.values())) != 4:
        return {'table': None, 'issues': [*pre_issues,
                                          {'code': 'ledger_columns_unaligned', 'page': page['page'],
                                           'role_map': roles}]}
    count_cluster_words = [word for word in band_all
                           if intervals[roles['count']][0] <= (_box(word)[0] + _box(word)[2]) / 2
                           <= intervals[roles['count']][1]]
    if any(not _PURE_NUMBER.fullmatch(_text(word['text'])) for word in count_cluster_words):
        return {'table': None, 'issues': [*pre_issues,
                                          {'code': 'ledger_columns_unaligned', 'page': page['page'],
                                           'reason': 'count_cluster_not_numeric'}]}

    def cluster_of(word):
        centre = (_box(word)[0] + _box(word)[2]) / 2
        for index, (left, right) in enumerate(intervals):
            if left <= centre <= right:
                return index
        return None

    issues, rows = pre_issues, []
    for anchor, (top, bottom), words_in_band in zip(anchors, row_bands, band_words):
        n_words = [word for word in words_in_band if cluster_of(word) == roles['n_opor']]
        type_words = [word for word in words_in_band if cluster_of(word) == roles['type']]
        name_words = [word for word in words_in_band if cluster_of(word) == roles['name']]
        count_words = [word for word in words_in_band if cluster_of(word) == roles['count']]
        outside = [word for word in words_in_band if cluster_of(word) is None]
        if outside:
            issues.append({'code': 'ledger_word_outside_columns', 'page': page['page'],
                           'raw_text': _text(' '.join(word['text'] for word in outside))})
        type_lines = _lines(type_words, height)
        mark_words = type_lines[0]['words'] if type_lines else []
        designation_words = [word for line in type_lines[1:] for word in line['words']]
        n_raw = _text(' '.join(word['text'] for word in n_words))
        numbers, ranges, unparsed = _number_list(n_raw)
        mark_raw = _text(' '.join(word['text'] for word in mark_words))
        count_raw = _text(' '.join(word['text'] for word in count_words))
        name_raw = _text(' '.join(word['text'] for word in name_words))
        if ranges:
            enumeration_status = 'enumeration_range_not_expanded'
        elif unparsed:
            enumeration_status = 'n_opor_cell_unparsed'
        elif len(set(numbers)) != len(numbers):
            enumeration_status = 'n_opor_duplicate_number'
        elif not _PURE_NUMBER.fullmatch(count_raw):
            enumeration_status = 'count_cell_unparsed'
        elif int(count_raw) != len(numbers):
            enumeration_status = 'count_enumeration_mismatch'
        else:
            enumeration_status = 'count_matches_enumeration'
        if mark_raw and _DESIGNATION_LINE.match(mark_raw):
            enumeration_status = 'mark_cell_unparsed'
        source_words = [word for cell in (n_words, mark_words, count_words) for word in cell]
        block_indices, missing = _native_block_indices(page, source_words)
        if missing:
            issues.append({'code': 'ledger_word_outside_native_block', 'page': page['page'],
                           'row_n_opor': n_raw, 'missing_words': missing})
        cell_boxes = {'n_opor': _cell_boxes(n_words, scale), 'mark': _cell_boxes(mark_words, scale),
                      'count': _cell_boxes(count_words, scale), 'name': _cell_boxes(name_words, scale)}
        row_words = source_words + name_words + designation_words
        rows.append({
            'page': page['page'], 'table_id': f'ledger:{table_index}:{page["page"]}',
            'group_label': group_raw, 'item_kind': 'support_ledger_row',
            'n_opor_raw': n_raw, 'numbers': numbers, 'number_ranges': ranges,
            'mark_raw': mark_raw or None,
            'designation_raw': _text(' '.join(word['text'] for word in designation_words)) or None,
            'name_raw': name_raw or None, 'count_raw': count_raw or None,
            'count_value': int(count_raw) if _PURE_NUMBER.fullmatch(count_raw) else None,
            'enumeration_status': enumeration_status,
            'cell_bboxes': cell_boxes,
            'bbox_pt': [min(_box(word)[0] for word in row_words or n_words),
                        min(_box(word)[1] for word in row_words or n_words),
                        max(_box(word)[2] for word in row_words or n_words),
                        max(_box(word)[3] for word in row_words or n_words)],
            'native_block_indices': block_indices,
            'status': 'verified_source' if not missing else 'unverified_source',
        })
    footer_total = None
    if footer_line is not None:
        footer_numbers = [word for word in footer_line['words']
                          if _PURE_NUMBER.fullmatch(_text(word['text']))
                          and cluster_of(word) is not None
                          and cluster_of(word) == roles['count']]
        if len(footer_numbers) == 1:
            footer_total = int(_text(footer_numbers[0]['text']))
        else:
            issues.append({'code': 'ledger_footer_total_unparsed', 'page': page['page']})
    sheet_hint = _sheet_for_group(group_raw)
    for row in rows:
        row['sheet_hint'] = sheet_hint
    proven_rows = [row for row in rows if row['enumeration_status'] == 'count_matches_enumeration']
    if footer_total is not None and proven_rows and \
            sum(row['count_value'] for row in proven_rows) != footer_total:
        issues.append({'code': 'ledger_total_mismatch', 'page': page['page'],
                       'footer_total': footer_total,
                       'row_total': sum(row['count_value'] for row in proven_rows)})
    table = {
        'table_id': f'ledger:{table_index}:{page["page"]}', 'page': page['page'],
        'title': {'text': _TITLE_PHRASE, 'bbox_pt': title['bbox_pt'],
                  'bbox_px': _px(title['bbox_pt'], scale)},
        'group_label': group_raw, 'sheet_hint': sheet_hint,
        'headers': {role: {'text': _text(header[role]['text']), 'bbox_pt': _box(header[role])}
                    for role in ('n_opor', 'type', 'name', 'count')},
        'columns': [{'role': 'n_opor', 'left': x_band[0], 'right': boundary},
                    *[{'role': role, 'left': intervals[index][0], 'right': intervals[index][1]}
                      for role, index in sorted(roles.items(), key=lambda item: item[1])]],
        'rows': rows,
        'footer_total': footer_total,
        'bbox_pt': [min(x_band[0], _box(header['n_opor'])[0]),
                    title['bbox_pt'][1],
                    max(x_band[1], max(interval[1] for interval in intervals)),
                    max([row['bbox_pt'][3] for row in rows] or [header['bottom']])],
    }
    table['bbox_px'] = _px(table['bbox_pt'], scale)
    return {'table': table, 'issues': issues}


def _sheet_class(voltage):
    value = voltage.replace(',', '.')
    if value.startswith('0'):
        return '0,4'
    if value in {'6', '10', '6.10', '6/10', '6-10'}:
        return '6-10'
    return None


def _sheet_for_group(group_raw):
    """Map a ledger group label to a registered sheet by its voltage class."""
    from .sheet_layouts import SHEET_ROW_PLANS
    match = _GROUP_VOLTAGE.search(group_raw or '')
    if not match:
        return None
    group_class = _sheet_class(match[1])
    if group_class is None:
        return None
    for sheet in SHEET_ROW_PLANS:
        sheet_match = _SHEET_VOLTAGE.search(sheet)
        if not sheet_match:
            continue
        first = sheet_match[1].replace(',', '.')
        second = (sheet_match[2] or '').replace(',', '.')
        if group_class == '0,4' and first.startswith('0'):
            return sheet
        if group_class == '6-10' and second in {'6.10', '6/10', '10'}:
            return sheet
    return None


def collect_support_ledger_tables(extracted, *, words_reader=None, pages=None):
    """Return proven support-ledger tables, flat rows and open issues.

    ``words_reader(extracted, page) -> (words, error)`` may replace the PDF
    reader for saved-evidence tests. Rows are review evidence: each carries
    the enumerated support numbers, the mark cell and the count cell with
    their word boxes, plus the atomic ``count == enumeration`` check.
    """
    reader = words_reader or _source_words
    tables, rows, issues = [], [], []
    for page in (extracted.get('pages') or []):
        if pages is not None and page['page'] not in pages:
            continue
        if not ((page.get('native_text') or {}).get('blocks')):
            continue
        words, error = reader(extracted, page)
        if error:
            issues.append({'code': error, 'page': page['page'],
                           'message': 'support ledger table not read without the verified PDF word grid'})
            continue
        if not words:
            continue
        height = _height(words)
        if not height:
            continue
        for title in _titles(_lines(words, height), height):
            result = _ledger_table(extracted, page, words, title, table_index=len(tables))
            issues.extend(result['issues'])
            if result['table'] is None:
                continue
            tables.append(result['table'])
            rows.extend(result['table']['rows'])
    return {'tables': tables, 'rows': rows, 'issues': issues}


def _ledger_rows(ledger, sheet):
    eligible = []
    if ledger is not None:
        rows = ledger['rows'] if 'rows' in ledger else ledger
        for row in rows:
            if row.get('enumeration_status') != 'count_matches_enumeration':
                continue
            if row.get('status') != 'verified_source':
                continue
            if sheet is not None and row.get('sheet_hint') != sheet:
                continue
            eligible.append(row)
    return eligible


def _parent_numbers(facts, entities):
    numbers = {}
    for fact in facts['facts']:
        if (fact['field_key'] == 'support.drawing_label'
                and fact['entity_id'] in entities
                and fact['status'] in {'present', 'derived'}):
            number = support_number(str(fact['normalized_value']))
            if number:
                numbers[fact['entity_id']] = number
    return numbers


def _fact(field_key, entity, candidate, *, rule_id):
    group = resolve_fact_group(field_key=field_key, entity_hint=entity,
                               candidates=[candidate], rule_id=rule_id)
    return _fact_from_group(group)


def _refresh_entities(extracted, facts):
    """Rebuild the entity table after appended facts, without duplicating issues.

    ``_entity_table`` derives entities and their parent-resolution issues from
    the current fact list, so the regenerated ``ENTITY_PARENT_UNRESOLVED``
    batch replaces the stale one instead of accumulating copies.
    """
    from .structured_facts import _entity_table
    document = extracted.get('document') or facts.get('document') or {}
    entities, issues = _entity_table(document, facts['facts'],
                                     facts.get('unbound_components') or [],
                                     facts.get('project_metadata'))
    facts['entities'] = entities
    kept = [issue for issue in facts.get('review_issues', [])
            if issue.get('code') != 'ENTITY_PARENT_UNRESOLVED']
    facts['review_issues'] = kept + [issue for issue in issues
                                     if issue.get('code') == 'ENTITY_PARENT_UNRESOLVED']


def _provenance(extracted, page, row, number, *, scale):
    boxes = []
    for key in ('n_opor', 'mark', 'count'):
        box = (row['cell_bboxes'] or {}).get(key) or {}
        boxes.append((key, box.get('bbox_pt')))
    config = {'rule_id': _LEDGER_MARK_RULE, 'table_id': row['table_id'],
              'group_label': row['group_label'], 'support_number': number,
              'n_opor_raw': row['n_opor_raw'], 'mark_raw': row['mark_raw'],
              'count_raw': row['count_raw'],
              'enumeration_numbers': row['numbers'],
              'enumeration_status': row['enumeration_status'],
              'atomic_check': 'row count equals enumerated N опор entries; '
                              'one object per enumerated number'}
    proof = []
    for key, box in boxes:
        px = _px(box, scale) if (box and scale) else None
        proof.append(Provenance(
            extracted['document']['sha256'], row['page'],
            tuple(px) if px else None,
            'direct_text', 'pymupdf.words',
            {**config, 'cell_role': key}, int(round(scale * 72)) if scale else None))
    return tuple(proof)


def plan_ledger_support_rows(extracted, facts, bindings, review, profile, *,
                             ledger=None, pages=None, words_reader=None):
    """Allocate template support rows for ledger-enumerated опоры with no parent row.

    Only numbers absent from the existing row entities get a row; the identity
    facts cite the enumeration cell itself, so a planned support is still a
    source-named опора, never an invented entity. Capacity follows the
    registered template plan and every overflow stays in review.
    """
    from .local_review import SUPPORT_COLUMNS
    from .sheet_layouts import SHEET_ROW_PLANS
    import copy as _copy
    facts, bindings, review = _copy.deepcopy((facts, bindings, review))
    if ledger is None:
        ledger = collect_support_ledger_tables(extracted, words_reader=words_reader, pages=pages)
    sheet = review['sheet']
    if sheet not in SHEET_ROW_PLANS or sheet not in profile['sheets']:
        review['support_ledger_rows'] = []
        return facts, bindings, review
    sheet_profile = profile['sheets'][sheet]
    plan = SHEET_ROW_PLANS[sheet]
    digest = extracted['document']['sha256']
    existing = _parent_numbers(facts, set(bindings['row_entities'].get(sheet, {}).values()))
    rows_by_number = {}
    for row in _ledger_rows(ledger, sheet):
        for number in row['numbers']:
            rows_by_number.setdefault(number, []).append(row)
    records = []
    planned = [number for number in sorted(rows_by_number, key=lambda value: int(value))
               if number not in existing.values()]
    anchors = plan.get('support_rows')
    if anchors is None:
        allowed = sheet_profile['allowed_write_cells']
        header_row = int(plan.get('project_row', sheet_profile['body_start_row']))
        sequential = sorted(int(cell[1:]) for cell in allowed
                            if re.fullmatch(r'O[0-9]+', cell) and int(cell[1:]) > header_row
                            and f'N{cell[1:]}' in allowed and f'P{cell[1:]}' in allowed)
        anchors = sequential[:-1]
    available = [anchor for anchor in anchors if str(anchor) not in bindings['row_entities'].get(sheet, {})]
    occupied = {(binding['sheet'], binding['cell']) for binding in bindings['bindings']}
    paths = sheet_profile['header_paths']
    allowed = sheet_profile['allowed_write_cells']
    scale = None
    pages_by_number = {page['page']: page for page in extracted['pages']}
    for number in planned:
        if not available:
            records.append({'support_number': number, 'status': 'ROW_CAPACITY_EXCEEDED'})
            continue
        row_candidates = rows_by_number[number]
        if len(row_candidates) != 1:
            records.append({'support_number': number, 'status': 'ledger_parent_conflict',
                            'marks': [row['mark_raw'] for row in row_candidates]})
            continue
        row = row_candidates[0]
        entity = f'support:{digest[:12]}:ledger:{number}'
        if any(fact['entity_id'] == entity for fact in facts['facts']):
            records.append({'support_number': number, 'status': 'entity_already_present', 'entity_id': entity})
            continue
        slot = available.pop(0)
        bindings['row_entities'].setdefault(sheet, {})[str(slot)] = entity
        review.setdefault('rows', []).append(
            {'row': slot, 'entity_id': entity,
             'description': 'Опора по сводной ведомости: №' + number})
        page = pages_by_number[row['page']]
        scale = _scale(page) or scale
        proof = _provenance(extracted, page, row, number, scale=scale)
        label = Candidate(f'№{number}', f'№{number}', None, 'support_drawing_label',
                          'document_text', proof, None, None)
        kind = Candidate(row['name_raw'] or 'опора', 'опора', None, 'support_kind',
                         'document_text', proof, None, None)
        record = {'support_number': number, 'entity_id': entity, 'row': slot,
                  'mark': row['mark_raw'], 'status': 'planned_from_ledger',
                  'identity_cells': []}
        for field_key, candidate in (
                ('support.drawing_label', label),
                ('support.object_kind', kind)):
            fact = _fact(field_key, entity, candidate, rule_id=_LEDGER_IDENTITY_RULE)
            facts['facts'].append(fact)
            column = SUPPORT_COLUMNS[field_key]
            cell = f'{column}{slot}'
            if cell in allowed and (sheet, cell) not in occupied:
                bindings['bindings'].append({'fact_id': fact['fact_id'], 'entity_id': entity,
                                             'sheet': sheet, 'cell': cell, 'row': slot,
                                             'row_role': 'support',
                                             'semantic_header_path': paths[column]})
                occupied.add((sheet, cell))
                record['identity_cells'].append(cell)
        records.append(record)
    review['support_ledger_rows'] = records
    _refresh_entities(extracted, facts)
    require_valid('structured_facts', facts)
    return facts, bindings, review


def apply_support_ledger_marks(extracted, facts, bindings, review, profile, *,
                               ledger=None, pages=None, words_reader=None):
    """Write the atomic mark + object-count pair for parents proven by number.

    A parent is proven only when its own ``support.drawing_label`` number
    appears in exactly one eligible ledger row of the same sheet. The pair
    ``support.plan_mark`` (column «Марка») and ``support.object_count``
    (column «Кол-во объектов») is written together or not at all; every
    unmatched ledger number stays in review as an explicit record.
    """
    from .mapping import _APPROVED_HEADERS, _normalized_header
    import copy as _copy
    facts, bindings, review = _copy.deepcopy((facts, bindings, review))
    if ledger is None:
        ledger = collect_support_ledger_tables(extracted, words_reader=words_reader, pages=pages)
    sheet = review['sheet']
    sheet_profile = profile['sheets'][sheet]
    paths = sheet_profile['header_paths']
    allowed = sheet_profile['allowed_write_cells']
    occupied = {(binding['sheet'], binding['cell']) for binding in bindings['bindings']}
    digest = extracted['document']['sha256']
    pages_by_number = {page['page']: page for page in extracted['pages']}

    def target_column(field_key):
        approved = _APPROVED_HEADERS.get(field_key, set())
        for column, header in paths.items():
            if _normalized_header(header) in approved:
                return column
        return None

    columns = {field: target_column(field) for field in ('support.plan_mark', 'support.object_count')}
    entities = dict(bindings['row_entities'].get(sheet, {}))
    numbers = _parent_numbers(facts, set(entities.values()))
    rows_by_number = {}
    for row in _ledger_rows(ledger, sheet):
        for number in row['numbers']:
            rows_by_number.setdefault(number, []).append(row)
    lookup = {(fact['field_key'], fact['entity_id']): fact for fact in facts['facts']}
    records = []
    written = []
    for row_number, entity_row in sorted(entities.items(), key=lambda item: int(item[0])):
        entity = entity_row
        number = numbers.get(entity)
        record = {'entity_id': entity, 'row': int(row_number),
                  'support_number': number, 'page': None, 'mark': None, 'count': None}
        records.append(record)
        if number is None:
            record['status'] = 'parent_number_unavailable'
            continue
        row_candidates = rows_by_number.get(number, [])
        record['page'] = row_candidates[0]['page'] if row_candidates else None
        if len(row_candidates) != 1:
            record['status'] = ('ledger_parent_conflict' if row_candidates
                                 else 'ledger_parent_unproven')
            record['marks'] = [row['mark_raw'] for row in row_candidates]
            continue
        row = row_candidates[0]
        record.update(mark=row['mark_raw'], count=1, group_label=row['group_label'],
                      enumeration=row['numbers'], n_opor_raw=row['n_opor_raw'],
                      count_raw=row['count_raw'], table_id=row['table_id'])
        if not columns.get('support.plan_mark') or not columns.get('support.object_count'):
            record['status'] = 'target_column_unregistered'
            continue
        if row['mark_raw'] is None:
            record['status'] = 'mark_cell_unparsed'
            continue
        page = pages_by_number[row['page']]
        proof = _provenance(extracted, page, row, number, scale=_scale(page))
        targets = {}
        blocked = None
        for field_key, value in (('support.plan_mark', row['mark_raw']),
                                 ('support.object_count', 1)):
            column = columns[field_key]
            cell = f'{column}{row_number}'
            if cell not in allowed:
                blocked = blocked or 'target_cell_forbidden'
                continue
            fact = lookup.get((field_key, entity))
            if fact is not None and fact['status'] in {'present', 'derived'}:
                if fact['normalized_value'] == value:
                    blocked = blocked or 'already_present'
                    targets[field_key] = None
                    continue
                blocked = 'existing_value_conflict'
                break
            if (sheet, cell) in occupied:
                blocked = blocked or 'cell_occupied'
                continue
            targets[field_key] = (fact, cell, column)
        if blocked:
            record['status'] = blocked
            continue
        payload = {'schema_version': '1.0.0', 'enumeration': row['numbers'],
                   'row_count': row['count_value'], 'mark_raw': row['mark_raw'],
                   'group_label': row['group_label'], 'page': row['page'],
                   'rule': 'row count equals enumerated N опор entries; '
                           'one object per enumerated number'}
        count_candidate = Candidate(json.dumps(payload, ensure_ascii=False, sort_keys=True),
                                    1, None, 'support_object_count', 'document_text',
                                    proof, None, None)
        mark_candidate = Candidate(row['mark_raw'], row['mark_raw'], None,
                                   'support_plan_mark', 'document_text', proof, None, None)
        inputs = {'support_number': number, 'enumeration': row['numbers'],
                  'row_count': row['count_value'], 'count_raw': row['count_raw'],
                  'n_opor_raw': row['n_opor_raw'], 'table_id': row['table_id'],
                  'page': row['page'], 'group_label': row['group_label']}
        digest_json = json.dumps({'inputs': inputs, 'output_value': 1},
                                 ensure_ascii=False, sort_keys=True)
        derivation_id = f'{_LEDGER_COUNT_FORMULA}:{hashlib.sha256(digest_json.encode("utf-8")).hexdigest()}'
        count_fact = _fact('support.object_count', entity, count_candidate,
                           rule_id=_LEDGER_COUNT_FORMULA)
        count_fact['derivation_id'] = derivation_id
        mark_fact = _fact('support.plan_mark', entity, mark_candidate,
                          rule_id=_LEDGER_MARK_RULE)
        facts['facts'].extend([mark_fact, count_fact])
        facts['derivations'].append({
            'derivation_id': derivation_id, 'formula_id': _LEDGER_COUNT_FORMULA,
            'formula_version': '1.0',
            'expression': 'the ledger row count equals its enumerated N опор entries, '
                          'so each enumerated support number denotes exactly one object',
            'inputs': inputs, 'output_value': '1', 'output_unit': ''})
        cells = []
        for field_key, fact in (('support.plan_mark', mark_fact),
                                ('support.object_count', count_fact)):
            column = columns[field_key]
            cell = f'{column}{row_number}'
            bindings['bindings'].append({'fact_id': fact['fact_id'], 'entity_id': entity,
                                         'sheet': sheet, 'cell': cell, 'row': int(row_number),
                                         'row_role': 'support',
                                         'semantic_header_path': paths[column]})
            occupied.add((sheet, cell))
            cells.append(cell)
        record['status'] = 'written'
        record['target_cells'] = cells
        written.append(record)
    unmatched = []
    parent_numbers = set(numbers.values())
    for number, rows_for_number in sorted(rows_by_number.items(), key=lambda item: int(item[0])):
        if number in parent_numbers:
            continue
        unmatched.append({'support_number': number, 'status': 'parent_unresolved',
                          'page': rows_for_number[0]['page'],
                          'mark': rows_for_number[0]['mark_raw'],
                          'enumeration': rows_for_number[0]['numbers'],
                          'group_label': rows_for_number[0]['group_label']})
    review['support_ledger_bindings'] = records + unmatched
    _refresh_entities(extracted, facts)
    require_valid('structured_facts', facts)
    return facts, bindings, review
