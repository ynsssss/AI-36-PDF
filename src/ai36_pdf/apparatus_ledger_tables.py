"""Apparatus (коммутационные/заземляющие) ledger rows proven per support.

The «Ведомость коммутационных и заземляющих аппаратов» is the second ведомость
on the plan-trace page that names concrete опоры in the source itself: every
row enumerates support numbers («N опор»), carries the apparatus designation
(«Обозначение, лист типового проекта»), its name («Наименование») and a count
(«Кол.»). A row allocates one apparatus per enumerated support only when its
count equals the enumeration, exactly like the support ledger's atomic rule.

An apparatus object is admitted from its own table evidence: the group header
(тип/напряжение цепи, e.g. «Одноцепные ВЛЗ-10кВ») plus the enumerated support
number prove «аппарат на опоре №N» within the source table, not a link to
an external support or line entity. Norms and ranges stay literal; no count
is ever divided or distributed.
"""
from __future__ import annotations

import hashlib
import json
import re

from .contracts import Candidate, Provenance
from .structured_facts import _entity_table
from .support_identity import support_number
from .support_ledger_tables import (
    _DESIGNATION_LINE,
    _NUMBER_TOKEN,
    _PURE_NUMBER,
    _RANGE_TOKEN,
    _fact,
    _lines,
    _number_list,
    _sheet_for_group,
)
from .support_quantity_tables import (
    _box, _height, _native_block_indices, _px, _scale, _source_words, _text,
)
from .validation import require_valid

_TITLE_PHRASE = 'ведомость коммутационных и заземляющих аппаратов'
_COUNT_HEADER = re.compile(r'^кол\.?$', re.I)
_N_HEADER = re.compile(r'^[N№]$', re.I)
_OPOR_HEADER = re.compile(r'^опор:?$', re.I)
_NAME_HEADER = re.compile(r'^наименование$', re.I)
_DESIGNATION_HEADER = re.compile(r'^обозначение,?$', re.I)
_DESIGNATION_REST = re.compile(r'^(?:лист|типового|проекта)$', re.I)
_VEDOMOST_WORD = re.compile(r'ведомост', re.I)
_APPARATUS_IDENTITY_RULE = 'table.apparatus_ledger_equipment.v1'
_APPARATUS_COUNT_FORMULA = 'table.apparatus_ledger_object_count.v1'
_NAMED_BUILD_SECTION = re.compile(r'строящаяся вл[зи]?-?\s*\d+(?:[.,]\d+)?\s*кв\s+«[^«»]+»', re.I)
EQUIPMENT_COLUMNS = {'equipment.kind': 'N', 'equipment.name': 'O',
                     'equipment.mark': 'P', 'equipment.quantity': 'Q'}


def _apparatus_titles(lines, height):
    """Find the five-word «Ведомость коммутационных и заземляющих аппаратов»."""
    found = []
    words_expected = _TITLE_PHRASE.split()
    for line in lines:
        words = line['words']
        for index, word in enumerate(words):
            if _text(word['text']).casefold() != words_expected[0] or index + 5 > len(words):
                continue
            band = words[index:index + 5]
            if any(_box(band[i + 1])[0] - _box(band[i])[2] > 2 * height for i in range(4)):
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


def _apparatus_header(below, height):
    """Locate the N опор / Обозначение / Наименование / Кол. header words.

    Every role is pinned by x-order like the support ledger header: N опор <
    Обозначение < Наименование < Кол., and the «лист типового проекта» words
    must sit between «N опор» and «Наименование».
    """
    n_words = [word for word in below if _N_HEADER.fullmatch(_text(word['text']))]
    opor_words = [word for word in below if _OPOR_HEADER.fullmatch(_text(word['text']))]
    count_words = [word for word in below if _COUNT_HEADER.fullmatch(_text(word['text']))]
    name_words = [word for word in below if _NAME_HEADER.fullmatch(_text(word['text']))]
    designation_words = [word for word in below
                          if _DESIGNATION_HEADER.fullmatch(_text(word['text']))]
    pairs = [(n, o) for n in n_words for o in opor_words
             if _same_line(n, o, height) and _box(o)[0] >= _box(n)[2]
             and _box(o)[0] - _box(n)[2] <= 1.5 * height]
    if not pairs:
        return None
    n_word, opor_word = pairs[0]
    designations = [word for word in designation_words if _box(word)[0] > _box(opor_word)[2]]
    if not designations:
        return None
    designation_word = designations[0]
    names = [word for word in name_words if _box(word)[0] > _box(designation_word)[2]]
    if not names:
        return None
    name_word = names[0]
    counts = [word for word in count_words if _box(word)[0] > _box(name_word)[2]]
    if not counts:
        return None
    count_word = counts[0]
    rest = [word for word in below if _DESIGNATION_REST.fullmatch(_text(word['text']))
            and _box(opor_word)[2] < _box(word)[0] < _box(name_word)[0]]
    designation_left = min([_box(word)[0] for word in [designation_word, *rest]])
    bottom = max(_box(word)[3] for word in [n_word, opor_word, count_word, name_word,
                                            designation_word, *rest])
    return {'n_opor': n_word, 'opora': opor_word, 'designation': designation_word,
            'name': name_word, 'count': count_word,
            'designation_left': designation_left, 'bottom': bottom}


def _n_opor_boundary(header):
    return (_box(header['opora'])[2] + header['designation_left']) / 2


def _cell_boxes(words, scale):
    if not words:
        return None
    box = [min(_box(word)[0] for word in words), min(_box(word)[1] for word in words),
           max(_box(word)[2] for word in words), max(_box(word)[3] for word in words)]
    return {'bbox_pt': box, 'bbox_px': _px(box, scale)}


def _cluster_intervals(words, height):
    """Merge word boxes into x clusters separated by real column gaps.

    The apparatus ledger packs its «Обозначение» and «Наименование» columns
    much tighter than the сводная ведомость does (intra-column word gaps stay
    below ~2pt while the designation/name boundary is ~8-10pt), so the merge
    window is a fraction of the word height. A document with different
    geometry fails the header sanity checks loudly instead of silently
    misassigning a cell.
    """
    intervals = []
    for word in sorted(words, key=lambda item: _box(item)[0]):
        box = _box(word)
        if intervals and box[0] - intervals[-1][1] <= 0.35 * height:
            intervals[-1][1] = max(intervals[-1][1], box[2])
        else:
            intervals.append([box[0], box[2]])
    return intervals


def _apparatus_table(extracted, page, words, title, *, table_index):
    """Parse one apparatus ledger from its title down to the next ведомость."""
    height = _height(words)
    ordered = sorted(words, key=lambda item: (_box(item)[1] + _box(item)[3]) / 2)
    below = [word for word in ordered
             if (_box(word)[1] + _box(word)[3]) / 2 > title['bbox_pt'][3]
             and (_box(word)[1] + _box(word)[3]) / 2 <= title['bbox_pt'][3] + 5.5 * height]
    header = _apparatus_header(below, height)
    if header is None:
        return {'table': None, 'issues': [{'code': 'apparatus_header_unrecognized',
                                           'page': page['page'],
                                           'title_bbox_pt': title['bbox_pt']}]}
    boundary = _n_opor_boundary(header)
    x_band = [_box(header['n_opor'])[0] - 3.5 * height, _box(header['count'])[2] + 3.5 * height]
    scale = _scale(page)
    body = [word for word in ordered
            if (_box(word)[1] + _box(word)[3]) / 2 > header['bottom']
            and x_band[0] <= (_box(word)[0] + _box(word)[2]) / 2 <= x_band[1]]
    lines = _lines(body, height)

    def n_cell(line):
        return [word for word in line['words']
                if (_box(word)[0] + _box(word)[2]) / 2 < boundary]

    def _enumeration_cell(cell):
        return all(_NUMBER_TOKEN.fullmatch(_text(word['text']))
                   or _RANGE_TOKEN.fullmatch(_text(word['text'])) for word in cell)

    body_limit = None
    for line in lines:
        texts = [_text(word['text']) for word in line['words']]
        if any(_VEDOMOST_WORD.search(text) for text in texts):
            body_limit = line['top'] - 0.5 * height
            break
    if body_limit is None:
        # Without a following ведомость title the body cannot run to the page
        # bottom: it stops after the last enumeration row plus its wrap lines.
        anchorish = [line for line in lines if n_cell(line) and _enumeration_cell(n_cell(line))]
        body_limit = (anchorish[-1]['centre'] + 4 * height) if anchorish else header['bottom']
    body = [word for word in body if (_box(word)[1] + _box(word)[3]) / 2 < body_limit]
    lines = _lines(body, height)

    # A row anchor is a line whose N опор cell is a plain number list or a
    # literal range token; ranges form their own row and are never expanded,
    # so they cannot contaminate a neighbouring row's cells.
    anchors, pre_issues = [], []
    for line in lines:
        cell = n_cell(line)
        if not cell:
            continue
        if _enumeration_cell(cell):
            anchors.append(line)
        else:
            pre_issues.append({'code': 'apparatus_n_opor_line_skipped', 'page': page['page'],
                               'raw_text': _text(' '.join(word['text'] for word in cell)),
                               'reason': 'enumeration cell is not a number list or range'})
    if not anchors:
        return {'table': None, 'issues': [*pre_issues,
                                          {'code': 'apparatus_rows_unrecognized',
                                           'page': page['page'],
                                           'title_bbox_pt': title['bbox_pt']}]}
    group_lines = [line for line in lines if line['top'] < anchors[0]['centre'] - 2.2 * height]
    group_raw = _text(' '.join(word['text'] for line in group_lines for word in line['words']))
    # A group is a positive scope anchor only when it is a named construction
    # section, immediately between this table's headers and first row, with
    # no second such section in the reconstructed body.
    section = None
    if len(group_lines) == 1 and _NAMED_BUILD_SECTION.fullmatch(group_raw):
        group_words = group_lines[0]['words']
        box = _cell_boxes(group_words, scale)['bbox_pt']
        indices, missing = _native_block_indices(page, group_words)
        if (len(indices) == 1 and not missing
                and 0 <= box[1] - header['bottom'] <= 3 * height
                and 0 <= anchors[0]['centre'] - box[3] <= 4 * height
                and x_band[0] <= box[0] <= box[2] <= x_band[1]
                and x_band[0] <= title['bbox_pt'][0] <= title['bbox_pt'][2] <= x_band[1]
                and not any(_NAMED_BUILD_SECTION.fullmatch(_cell_text(line['words'], height))
                            for line in lines[len(group_lines):])):
            block = page['native_text']['blocks'][indices[0]]
            if (_text(block['text']) == group_raw
                    and all(abs(a - b) <= 1 for a, b in zip(box, block['bbox_pt']))):
                section = {'evidence_ref': f"p{page['page']}:native_text:{indices[0]}",
                           'text': group_raw, 'bbox_pt': box}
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
                                          {'code': 'apparatus_columns_unaligned',
                                           'page': page['page'],
                                           'title_bbox_pt': title['bbox_pt'],
                                           'x_intervals': intervals}]}
    # The header words are pinned in x-order (N опор < Обозначение <
    # Наименование < Кол.) by construction, so the four clusters map to the
    # four roles by the same order; each header centre must still sit within
    # its cluster's tolerance band or the table fails loudly.
    roles = {role: index
             for index, role in enumerate(('n_opor', 'designation', 'name', 'count'))}
    for role, index in roles.items():
        left, right = intervals[index]
        centre = (_box(header[role])[0] + _box(header[role])[2]) / 2
        if not (left - 2.5 * height <= centre <= right + 2.5 * height):
            return {'table': None, 'issues': [*pre_issues,
                                              {'code': 'apparatus_columns_unaligned',
                                               'page': page['page'], 'role': role}]}
    count_cluster_words = [word for word in band_all
                           if intervals[roles['count']][0] <= (_box(word)[0] + _box(word)[2]) / 2
                           <= intervals[roles['count']][1]]
    if any(not _PURE_NUMBER.fullmatch(_text(word['text'])) for word in count_cluster_words):
        return {'table': None, 'issues': [*pre_issues,
                                          {'code': 'apparatus_columns_unaligned',
                                           'page': page['page'],
                                           'reason': 'count_cluster_not_numeric'}]}

    def cluster_of(word):
        centre = (_box(word)[0] + _box(word)[2]) / 2
        for index, (left, right) in enumerate(intervals):
            if left <= centre <= right:
                return index
        return None

    issues, rows = pre_issues, []
    for row_index, (anchor, (top, bottom), words_in_band) in enumerate(zip(anchors, row_bands, band_words)):
        n_words = [word for word in words_in_band if cluster_of(word) == roles['n_opor']]
        designation_words = [word for word in words_in_band
                             if cluster_of(word) == roles['designation']]
        name_words = [word for word in words_in_band if cluster_of(word) == roles['name']]
        count_words = [word for word in words_in_band if cluster_of(word) == roles['count']]
        outside = [word for word in words_in_band if cluster_of(word) is None]
        if outside:
            issues.append({'code': 'apparatus_word_outside_columns', 'page': page['page'],
                           'raw_text': _text(' '.join(word['text'] for word in outside))})
        n_raw = _cell_text(n_words, height)
        numbers, ranges, unparsed = _number_list(n_raw)
        mark_raw = _cell_text(designation_words, height)
        name_raw = _cell_text(name_words, height)
        count_raw = _cell_text(count_words, height)
        if ranges or unparsed and not numbers:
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
        mark_status = ('mark_cell_unparsed'
                       if mark_raw and _DESIGNATION_LINE.match(mark_raw) else 'designation_ok')
        source_words = [word for cell in (n_words, designation_words, count_words, name_words)
                        for word in cell]
        block_indices, missing = _native_block_indices(page, source_words)
        if missing:
            issues.append({'code': 'apparatus_word_outside_native_block', 'page': page['page'],
                           'row_n_opor': n_raw, 'missing_words': missing})
        cell_boxes = {'n_opor': _cell_boxes(n_words, scale),
                      'mark': _cell_boxes(designation_words, scale),
                      'name': _cell_boxes(name_words, scale),
                      'count': _cell_boxes(count_words, scale)}
        rows.append({
            'page': page['page'],
            'table_id': f'apparatus:{table_index}:{page["page"]}',
            'row_index': row_index,
            'group_label': group_raw, 'item_kind': 'apparatus_ledger_row',
            'n_opor_raw': n_raw, 'numbers': numbers, 'number_ranges': ranges,
            'mark_raw': mark_raw or None, 'name_raw': name_raw or None,
            'count_raw': count_raw or None,
            'count_value': int(count_raw) if _PURE_NUMBER.fullmatch(count_raw) else None,
            'enumeration_status': enumeration_status, 'mark_status': mark_status,
            'cell_bboxes': cell_boxes,
            'bbox_pt': [min(_box(word)[0] for word in source_words or n_words),
                        min(_box(word)[1] for word in source_words or n_words),
                        max(_box(word)[2] for word in source_words or n_words),
                        max(_box(word)[3] for word in source_words or n_words)],
            'native_block_indices': block_indices,
            'status': 'verified_source' if not missing else 'unverified_source',
        })
    sheet_hint = _sheet_for_group(group_raw)
    for row in rows:
        row['sheet_hint'] = sheet_hint
    table = {
        'table_id': f'apparatus:{table_index}:{page["page"]}', 'page': page['page'],
        'title': {'text': _TITLE_PHRASE, 'bbox_pt': title['bbox_pt'],
                  'bbox_px': _px(title['bbox_pt'], scale)},
        'group_label': group_raw, 'sheet_hint': sheet_hint, 'named_line_section': section,
        'headers': {role: {'text': _text(header[role]['text']), 'bbox_pt': _box(header[role])}
                    for role in ('n_opor', 'designation', 'name', 'count')},
        'columns': [{'role': 'n_opor', 'left': x_band[0], 'right': boundary},
                    *[{'role': role, 'left': intervals[index][0], 'right': intervals[index][1]}
                      for role, index in sorted(roles.items(), key=lambda item: item[1])]],
        'rows': rows,
        'bbox_pt': [min(x_band[0], _box(header['n_opor'])[0]),
                    title['bbox_pt'][1],
                    max(x_band[1], max(interval[1] for interval in intervals)),
                    max([row['bbox_pt'][3] for row in rows] or [header['bottom']])],
    }
    table['bbox_px'] = _px(table['bbox_pt'], scale)
    return {'table': table, 'issues': issues}


def collect_apparatus_ledger_tables(extracted, *, words_reader=None, pages=None):
    """Return proven apparatus-ledger tables, flat rows and open issues.

    ``words_reader(extracted, page) -> (words, error)`` may replace the PDF
    reader for saved-evidence tests. Rows are review evidence: each carries
    the enumerated support numbers, the designation, name and count cells
    with their word boxes, plus the atomic ``count == enumeration`` check.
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
                           'message': 'apparatus ledger table not read without the verified PDF word grid'})
            continue
        if not words:
            continue
        height = _height(words)
        if not height:
            continue
        for title in _apparatus_titles(_lines(words, height), height):
            result = _apparatus_table(extracted, page, words, title, table_index=len(tables))
            issues.extend(result['issues'])
            if result['table'] is None:
                continue
            tables.append(result['table'])
            rows.extend(result['table']['rows'])
    return {'tables': tables, 'rows': rows, 'issues': issues}


def _cell_text(words, height):
    """Join a cell's words in reading order: lines bottom-up, x-sorted inside."""
    lines = _lines(words, height)
    return _text(' '.join(word['text'] for line in lines for word in line['words']))


def _kind_noun(name_raw):
    if not name_raw:
        return None
    token = _text(name_raw).split(' ')[0].strip(' ,;.:')
    return token or None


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


def _same_ledger_group(fact, group_label):
    """Classify review candidates only: a common group name is not a join."""
    wanted = _text(group_label or '').casefold()
    for entry in fact.get('provenance') or ():
        config = entry.get('config') or {}
        if not str(config.get('table_id') or '').startswith('ledger:'):
            continue
        if _text(str(config.get('group_label') or '')).casefold() == wanted:
            return True
    return False


def _provenance(extracted, page, table, row, number, *, scale):
    boxes = []
    for key in ('n_opor', 'mark', 'name', 'count'):
        box = (row['cell_bboxes'] or {}).get(key) or {}
        boxes.append((key, box.get('bbox_pt')))
    config = {'rule_id': _APPARATUS_IDENTITY_RULE, 'table_id': row['table_id'],
              'row_index': row['row_index'], 'native_block_indices': row['native_block_indices'],
              'table_title': table['title']['text'], 'group_label': row['group_label'],
              'support_number': number, 'n_opor_raw': row['n_opor_raw'],
              'mark_raw': row['mark_raw'], 'name_raw': row['name_raw'],
              'count_raw': row['count_raw'], 'enumeration_numbers': row['numbers'],
              'enumeration_status': row['enumeration_status'],
              'atomic_check': 'row count equals enumerated N опор entries; '
                              'one apparatus per enumerated number'}
    proof = []
    for key, box in boxes:
        px = _px(box, scale) if (box and scale) else None
        proof.append(Provenance(
            extracted['document']['sha256'], row['page'],
            tuple(px) if px else None,
            'direct_text', 'pymupdf.words',
            {**config, 'cell_role': key,
             'original_header': (table['headers'].get('designation' if key == 'mark' else key)
                                 or {}).get('text')},
            int(round(scale * 72)) if scale else None))
    return tuple(proof)


def _line_scope_proof(table, facts, bindings, review):
    """Require a direct citation to the named section from the selected header fact."""
    section = table.get('named_line_section')
    if not section:
        return None
    names = [item for item in (review.get('discovery') or {}).get('items', ())
             if item['field_key'] == 'line.name']
    if not names or any(_text(item['raw_value']) != section['text']
                        or item['evidence_refs'] != [section['evidence_ref']] for item in names):
        return None
    headers = {b['fact_id']: b for b in bindings['bindings']
               if b['sheet'] == review['sheet'] and b['row_role'] == 'line_header'}
    candidates = [f for f in facts['facts'] if f['field_key'] == 'line.name' and f['fact_id'] in headers]
    if len(candidates) != 1:
        return None
    fact = candidates[0]
    header = headers[fact['fact_id']]
    if (fact['status'] != 'present' or fact['entity_id'] != header['entity_id']
            or _text(fact['normalized_value']) != section['text'] or not any(
                p['method'] == 'direct_text' and p['page'] == table['page']
                and p['config'].get('evidence_id') == section['evidence_ref'] for p in fact['provenance'])):
        return None
    return {**section, 'page': table['page'], 'table_id': table['table_id'],
            'line_entity_id': header['entity_id'], 'line_header_cell': header['cell']}


def apparatus_owner_annotations(review, trace):
    """Attach scope to actual apparatus writes, without changing cell values/types."""
    owners = {r['entity_id']: r for r in review.get('apparatus_ledger_bindings', ())
              if r['status'] == 'written' and r.get('line_scope_proof')}
    for entry in trace:
        record = owners.get(entry['entity_id'])
        if (record is None or entry['sheet'] != review['sheet']
                or entry['cell'] not in record['target_cells']):
            continue
        proof = record['line_scope_proof']
        yield {'sheet': entry['sheet'], 'cell': entry['cell'],
               'comment': (f'Линия: {proof["text"]} (заголовок {proof["line_header_cell"]}). '
                           f'Ведомость коммутационных и заземляющих аппаратов, страница PDF '
                           f'{record["page"]}; опора №{record["support_number"]} по ведомости. '
                           'Связь с отдельной строкой опоры не установлена.')}


def apply_apparatus_ledger_equipment(extracted, facts, bindings, review, profile, *,
                                      apparatus=None, pages=None, words_reader=None):
    """Write the apparatus mark + quantity proven for a specific опора.

    An equipment object is admitted from its own atomic ledger row: the
    enumerated support number and the row's matched count prove one apparatus
    of the row designation on that table-local опора. Facts do not depend on
    row availability. A shared voltage group does not prove an external
    parent, and competing table scopes cannot share the primary-line sheet.
    """
    from .sheet_layouts import EQUIPMENT_ROW_SLOTS
    from .mapping import _APPROVED_HEADERS, _normalized_header
    import copy as _copy
    facts, bindings, review = _copy.deepcopy((facts, bindings, review))
    if apparatus is None:
        apparatus = collect_apparatus_ledger_tables(extracted, words_reader=words_reader,
                                                    pages=pages)
    sheet = review['sheet']
    review.setdefault('apparatus_ledger_rows', [])
    review.setdefault('apparatus_ledger_bindings', [])
    review.setdefault('apparatus_ledger_parent_proofs', [])
    if sheet not in profile['sheets'] or not apparatus['rows']:
        return facts, bindings, review
    records = []
    sheet_profile = profile['sheets'][sheet]
    paths = sheet_profile['header_paths']
    allowed = set(sheet_profile['allowed_write_cells'])
    occupied = {(binding['sheet'], binding['cell']) for binding in bindings['bindings']}
    digest = extracted['document']['sha256']
    pages_by_number = {page['page']: page for page in extracted['pages']}
    tables_by_id = {table['table_id']: table for table in apparatus['tables']}
    ambiguous_scope = sum(table['sheet_hint'] == sheet for table in tables_by_id.values()) > 1
    scope_proofs = {table_id: _line_scope_proof(table, facts, bindings, review)
                    for table_id, table in tables_by_id.items() if table['sheet_hint'] == sheet}

    def target_column(field_key):
        approved = _APPROVED_HEADERS.get(field_key, set())
        for column, header in paths.items():
            if _normalized_header(header) in approved:
                return column
        return None

    columns = {field: target_column(field) for field in EQUIPMENT_COLUMNS}
    allocations = []
    for row in apparatus['rows']:
        base = {'page': row['page'], 'table_id': row['table_id'],
                'group_label': row['group_label'], 'sheet_hint': row.get('sheet_hint'),
                'n_opor_raw': row['n_opor_raw'], 'numbers': list(row['numbers']),
                'number_ranges': list(row['number_ranges']),
                'mark_raw': row['mark_raw'], 'name_raw': row['name_raw'],
                'count_raw': row['count_raw'], 'count_value': row['count_value'],
                'enumeration_status': row['enumeration_status'],
                'mark_status': row['mark_status'],
                'cell_bboxes': row['cell_bboxes'], 'row_index': row['row_index']}
        if row.get('status') != 'verified_source':
            records.append({**base, 'status': 'unverified_source'})
            continue
        if row['enumeration_status'] != 'count_matches_enumeration':
            records.append({**base, 'status': row['enumeration_status']})
            continue
        if row['mark_status'] != 'designation_ok':
            records.append({**base, 'status': row['mark_status']})
            continue
        if row.get('sheet_hint') is not None and row['sheet_hint'] != sheet:
            # The group's voltage class belongs to another registered sheet;
            # the evidence is retained without any cross-sheet write.
            records.append({**base, 'status': 'sheet_out_of_run_scope'})
            continue
        if row.get('sheet_hint') is None:
            records.append({**base, 'status': 'group_voltage_class_unrecognized'})
            continue
        for number in row['numbers']:
            allocations.append((row, number, base))

    numbers_by_entity = _parent_numbers(facts, {entity['entity_id'] for entity in facts['entities']
                                               if entity['entity_type'] == 'support'})
    label_facts = {(fact['field_key'], fact['entity_id']): fact for fact in facts['facts']}
    slots = list(EQUIPMENT_ROW_SLOTS.get(sheet) or ())
    used_slots = {int(value) for value in bindings['row_entities'].get(sheet, {})}
    questions = review.setdefault('questions', [])
    new_records = {}
    fact_start = len(facts['facts'])
    known_entities = {entity['entity_id'] for entity in facts['entities']}
    for row, number, base in sorted(allocations, key=lambda item: (
            item[0]['table_id'], int(item[1]), item[0]['row_index'])):
        table_id = row['table_id']
        table = tables_by_id[table_id]
        record = {**base, 'support_number': number, 'status': None, 'row': None}
        records.append(record)
        candidates = sorted(entity for entity, value in numbers_by_entity.items()
                            if value == number)
        same_group = [entity for entity in candidates if _same_ledger_group(
            label_facts['support.drawing_label', entity], row['group_label'])]
        if same_group:
            record['parent_status'] = 'parent_link_unproven_ledger_scope'
        elif candidates:
            record['parent_status'] = 'parent_link_unproven_bare_number'
        else:
            # No support entity of this number exists in the run at all: the
            # apparatus stays a source-proven isolated object, nothing merges
            # and no foreign cell is touched.
            record['parent_status'] = 'parent_support_entity_absent'
        record['parent_candidates'] = {'proven': [], 'unproven_ledger_scope': same_group,
                                       'rejected_bare_number': [e for e in candidates if e not in same_group]}
        if row['mark_raw'] is None:
            record['status'] = 'mark_cell_empty'
            continue
        entity = f'equipment:{digest[:12]}:apparatus:{table_id}:{row["row_index"]}:{number}'
        record['entity_id'] = entity
        if entity in known_entities or entity in new_records:
            record['status'] = 'entity_already_present'
            continue
        new_records[entity] = record
        page = pages_by_number[row['page']]
        proof = _provenance(extracted, page, table, row, number, scale=_scale(page))
        kind = _kind_noun(row['name_raw'])
        payload = {'schema_version': '1.0.0', 'enumeration': row['numbers'],
                   'row_count': row['count_value'], 'mark_raw': row['mark_raw'],
                   'group_label': row['group_label'], 'page': row['page'],
                   'rule': 'row count equals enumerated N опор entries; '
                           'one apparatus per enumerated number'}
        count_candidate = Candidate(json.dumps(payload, ensure_ascii=False, sort_keys=True),
                                    1, None, 'equipment_object_count', 'document_text',
                                    proof, None, None)
        candidates_by_field = {
            'equipment.kind': (Candidate(kind, kind, None, 'equipment_kind',
                                         'document_text', proof, None, None)
                               if kind else None),
            'equipment.name': (Candidate(row['name_raw'], row['name_raw'], None,
                                         'equipment_name', 'document_text', proof, None, None)
                               if row['name_raw'] else None),
            'equipment.mark': Candidate(row['mark_raw'], row['mark_raw'], None,
                                        'equipment_mark', 'document_text', proof, None, None),
            'equipment.quantity': count_candidate,
        }
        inputs = {'support_number': number, 'enumeration': row['numbers'],
                  'row_count': row['count_value'], 'count_raw': row['count_raw'],
                  'n_opor_raw': row['n_opor_raw'], 'table_id': table_id, 'row_index': row['row_index'],
                  'page': row['page'], 'group_label': row['group_label'],
                  'mark_raw': row['mark_raw']}
        digest_json = json.dumps({'inputs': inputs, 'output_value': 1},
                                 ensure_ascii=False, sort_keys=True)
        derivation_id = f'{_APPARATUS_COUNT_FORMULA}:{hashlib.sha256(digest_json.encode("utf-8")).hexdigest()}'
        appended = {}
        for field_key, candidate in candidates_by_field.items():
            if candidate is None:
                continue
            fact = _fact(field_key, entity, candidate, rule_id=_APPARATUS_IDENTITY_RULE)
            if field_key == 'equipment.quantity':
                fact['derivation_id'] = derivation_id
            facts['facts'].append(fact)
            appended[field_key] = fact
        facts['derivations'].append({
            'derivation_id': derivation_id, 'formula_id': _APPARATUS_COUNT_FORMULA,
            'formula_version': '1.0',
            'expression': 'the apparatus ledger row count equals its enumerated N опор '
                           'entries, so each enumerated support number carries exactly '
                           'one apparatus of the row designation',
            'inputs': inputs, 'output_value': '1', 'output_unit': ''})
        if ambiguous_scope:
            record['status'] = 'apparatus_table_scope_ambiguous'
        elif not scope_proofs[table_id]:
            record['status'] = 'apparatus_line_scope_unproven'
        else:
            record['line_scope_proof'] = scope_proofs[table_id]
        if record['status']:
            if not any(q.get('apparatus_table_id') == table_id for q in questions):
                questions.append({'cells': 'строки аппаратов не созданы',
                    'question': (f'Ведомость аппаратов, страница PDF {row["page"]}, '
                                 f'раздел «{row["group_label"]}»: нет однозначной связи '
                                 'с линией в заголовке листа. Данные сохранены отдельно от строк линии.'),
                    'sources': [row['page']], 'code': record['status'], 'apparatus_table_id': table_id})
            continue
        if not columns['equipment.mark'] or not columns['equipment.quantity']:
            record['status'] = 'target_column_unregistered'
            continue
        available = []
        for slot in slots:
            if slot in used_slots:
                continue
            cells = {f'{columns[field]}{slot}' for field in appended if columns[field]}
            if cells <= allowed:
                available.append(slot)
                if not any((sheet, cell) in occupied for cell in cells):
                    break
        else:
            record['status'] = 'cell_occupied' if available else 'ROW_CAPACITY_EXCEEDED'
            continue
        target_cells = []
        for field_key, fact in appended.items():
            column = columns[field_key]
            if not column:
                continue
            cell = f'{column}{slot}'
            bindings['bindings'].append({'fact_id': fact['fact_id'], 'entity_id': entity,
                                          'sheet': sheet, 'cell': cell, 'row': int(slot),
                                          'row_role': 'equipment',
                                          'semantic_header_path': paths[column]})
            occupied.add((sheet, cell))
            target_cells.append(cell)
        bindings['row_entities'].setdefault(sheet, {})[str(slot)] = entity
        used_slots.add(slot)
        record.update(row=int(slot), status='written', target_cells=target_cells)
        description = f'Аппарат по ведомости: {row["mark_raw"]} (опора №{number})'
        review['apparatus_ledger_rows'].append(
            {'row': int(slot), 'entity_id': entity, 'description': description})
        if candidates:
            questions.append({
                'cells': ', '.join(target_cells),
                'question': (f'Аппарат «{row["mark_raw"]}» записан по ведомости стр. '
                             f'{row["page"]} на опору №{number} группы «{row["group_label"]}». '
                             f'Связь с объектом опоры №{number} не доказана; '
                             'сливать строки нельзя без '
                             'подтверждения принадлежности одной цепи.'),
                'sources': [row['page']],
                'code': 'apparatus_parent_link_unproven', 'entity_id': entity})
    review['apparatus_ledger_bindings'] = records
    if not new_records:
        return facts, bindings, review
    # Rebuilding the full registry would erase parents/identifiers proven upstream.
    entities, issues = _entity_table(extracted['document'], facts['facts'][fact_start:], (),
                                     facts.get('project_metadata'))
    for entity in entities:
        record = new_records.get(entity['entity_id'])
        if record is None:
            continue
        identifiers = [
            {'kind': 'apparatus_ledger_support_number', 'value': record['support_number'],
             'status': 'confirmed'},
            {'kind': 'apparatus_ledger_group_label', 'value': record['group_label'],
             'status': 'confirmed'},
            {'kind': 'apparatus_ledger_mark', 'value': record['mark_raw'],
             'status': 'confirmed'},
        ]
        entity['identifiers'] = identifiers + entity['identifiers']
        entity['status'] = 'provisional'
        facts['entities'].append(entity)
    facts['review_issues'].extend(issues)
    require_valid('structured_facts', facts)
    return facts, bindings, review
