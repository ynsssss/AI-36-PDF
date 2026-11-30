"""Read the split first cabinet row of a referenced installation specification.

The scope is the explicitly referenced installation volume, never a support.
No marks, quantities or parent claims are borrowed from nearby drawing text.
"""
import re
from collections import defaultdict

from .support_identity import support_mentions, support_ranges

_MARK = r'НКУ-ЩУ(?:-\d+)+'
_VOLUME = re.compile(r'ИСУЭ-СК\.ТР-Т([1-9]\d*)-\d{4}', re.I)
_FIELDS = {'equipment.' + key for key in ('mark', 'name', 'kind', 'quantity')}
_CONFUSABLES = str.maketrans('ABCEHKMOPTXY*', 'АВСЕНКМОРТХУХ')


def _flat(text):
    return ' '.join(text.split())


def _key(text):
    return re.sub(r'\s+', '', text.upper().translate(_CONFUSABLES))


def _one(values):
    values = list(values)
    return values[0] if len(values) == 1 else None


def _native_row(blocks):
    def block(pattern):
        return _one(r for r in blocks if re.fullmatch(pattern, _flat(r['text']), re.I))

    title = block(r'Таблица \d+ [-–—] Спецификация')
    head = block(r'Поз\.? Обозначение Наименование Ед\. изм\.')
    count = block(r'Кол-')
    suffix = block(r'во')
    mass = block(r'Масса')
    note = block(r'ед\.кг Примечание')
    if title is None or head is None or count is None or suffix is None or mass is None or note is None:
        return None
    x, y, right, bottom = head['bbox_px']
    qx, qy, qr, qb = count['bbox_px']
    height = bottom - y
    nr = note['bbox_px'][2]
    if not (title['bbox_px'][3] < y and right < qx < qr < mass['bbox_px'][0] < nr
            and all(y - height / 4 <= h['bbox_px'][1] < h['bbox_px'][3] <= bottom + height / 4
                    for h in (count, suffix, mass, note))
            and qx <= suffix['bbox_px'][0] < suffix['bbox_px'][2] <= qr
            and qy < suffix['bbox_px'][1] and qb <= suffix['bbox_px'][1]):
        return None
    # The next numbered full-width row bounds the blank-position cabinet row.
    # The combined right-hand block must run from Name to Note, across the
    # quantity header, with exactly one token per column (no inferred boxes).
    following = sorted((r for r in blocks if re.match(r'^\s*\d+\s*\n', r['text'])
                        and abs(r['bbox_px'][0] - x) < height
                        and r['bbox_px'][2] > qr
                        and bottom < r['bbox_px'][1] < bottom + 4 * height),
                       key=lambda r: r['bbox_px'][1])
    if not following or not re.match(r'^\s*1\s*\n', following[0]['text']):
        return None
    end = following[0]['bbox_px'][1]
    band = [r for r in blocks if x <= r['bbox_px'][0] < nr and bottom < r['bbox_px'][3]
            and r['bbox_px'][1] < end]
    if len(band) < 2 or any(r['bbox_px'][1] < bottom or r['bbox_px'][3] > end for r in band):
        return None
    body = _one(r for r in band if x < r['bbox_px'][0] < right < qx < qr < r['bbox_px'][2] <= nr
                and r['bbox_px'][2] > note['bbox_px'][0])
    if body is None:
        return None
    tokens = [line.strip() for line in body['text'].strip().splitlines()]
    if len(tokens) != 5:
        return None
    description, unit, qty, mass_value, comment = tokens
    if not (re.fullmatch(r'Щит уч[её]та;?', description, re.I) and unit.lower().rstrip('.') == 'шт'
            and re.fullmatch(r'[1-9][0-9]*', qty) and mass_value in ('-', '–', '—')
            and re.fullmatch(r'\d+\*?', comment)):
        return None
    bx, by, _, bb = body['bbox_px']
    left = sorted((r for r in band if r is not body), key=lambda r: r['bbox_px'][1])
    if not all(x + height / 2 < r['bbox_px'][0] < r['bbox_px'][2] < bx for r in left):
        return None
    if not (left[0]['bbox_px'][1] < bb and left[-1]['bbox_px'][3] > by):
        return None
    designation = _flat(' '.join(r['text'] for r in left))
    mark = re.match(rf'^({_MARK})\s', designation)
    if not (mark and re.fullmatch(rf'{_MARK}\s+\d+[хx×*]\d+[хx×*]\d+\s+мм\s+IP\d+\s+УХЛ\d+\s+\([^()]+\)',
                                  designation, re.I)):
        return None
    return dict(mark=mark[1], designation=designation, qty=qty, unit=unit,
                description=description.rstrip(';'), body=body, designation_blocks=left,
                geometry=[title, head, count, suffix, mass, note, following[0]])


def _installation_scope(row, blocks, native_pages):
    role = _one(r for r in blocks if _flat(r['text']).casefold() == 'схема установки')
    if not role:
        return None
    # Code and designation must belong to the installation title block, not
    # a second drawing or matching callout elsewhere on the sheet.
    lx, ly, rx, _ = role['bbox_px']
    title_band = [r for r in blocks if r['bbox_px'][0] < rx and r['bbox_px'][2] > lx
                  and r['bbox_px'][3] <= ly and r['bbox_px'][1] > row['body']['bbox_px'][3]]
    code = _one(r for r in title_band if _VOLUME.fullmatch(_flat(r['text'])))
    if not code:
        return None
    match = _VOLUME.fullmatch(_flat(code['text']))
    assert match is not None
    number = match[1]
    title_refs = [r for r in sorted(title_band, key=lambda r: r['bbox_px'][1])
                  if code['bbox_px'][3] < r['bbox_px'][1]]
    title = ' '.join(r['text'] for r in title_refs)
    if (_key(row['designation']) + 'НАОПОРЕ' not in _key(title)
            or support_mentions(title) or support_ranges(title)):
        return None
    covers = []
    for page, candidates in native_pages.items():
        if page >= role['page']:
            continue
        volume = _one(r for r in candidates if re.fullmatch(rf'Том\s*№\s*{number}', _flat(r['text']), re.I))
        cover_code = _one(r for r in candidates if _flat(r['text']) == _flat(code['text']))
        cover_designation = _one(r for r in candidates if re.match(r'Установка\s', _flat(r['text']), re.I)
                                 and _key(r['text']).startswith('УСТАНОВКА' + _key(row['designation']).split('(')[0]))
        if volume and cover_code and cover_designation:
            covers.append([volume, cover_code, cover_designation])
    cover = _one(covers)
    if cover:
        captions = [r for r in blocks if r['bbox_px'][2] < row['geometry'][1]['bbox_px'][0]
                    and _key(r['text']) == _key(row['designation'])]
        return number, [role, code, *title_refs, *cover], captions
    return None


def _narrative_aliases(row, number, page_records):
    for records in page_records.values():
        # Native blocks can contain several bullets; split before looking for
        # supports. An OCR clause can be split into consecutive numbered lines.
        chunks = []
        for r in records:
            for part in re.split(r'[§▪]|(?m:^\s*\d+[.)]\s+)', r['text']):
                if not part.strip():
                    continue
                if re.match(r'\s*Монтаж\s+ВЩУ\b', part, re.I):
                    chunks.append([(r, part)])
                elif chunks and len(chunks[-1]) < 3 and r['source'] == 'ocr':
                    last = chunks[-1][-1][0]
                    if r['block_index'] == last['block_index'] + 1 and (
                            re.match(r'\s*\(', part) or re.search(r'том\s*№', part, re.I)):
                        chunks[-1].append((r, part))
        for chunk in chunks:
            text = _flat(' '.join(part for _, part in chunk))
            without_volume = re.sub(r'\bтом\s*№\s*\d+', '', text, flags=re.I)
            key = _key(text)
            spec = _key(row['designation'])
            # Compare the complete specification, not the model. The bounded
            # OCR lookalike is used only for association, never as a reading.
            specs = (spec, re.sub(r'IР(?=\d+УХЛ)', '12', spec)) if chunk[0][0]['source'] == 'ocr' else (spec,)
            if any(re.search(re.escape('(' + s + ')') + rf'ТОМ№{number}(?!\d)', key) for s in specs):
                if support_mentions(without_volume) or support_ranges(without_volume):
                    yield None
                else:
                    yield from (r for r, _ in chunk)


def scoped_cabinet_rows(records):
    """Prove assignment, installation volume and specification row without a model."""
    pages = defaultdict(list)
    for r in records.values():
        if r['source'] in {'native_text', 'ocr'} and r.get('bbox_px'):
            pages[r['page'], r['source']].append(r)
    native = {p: rs for (p, source), rs in pages.items() if source == 'native_text'}
    schedules = []
    for blocks in native.values():
        row = _native_row(blocks)
        if row and (scope := _installation_scope(row, blocks, native)):
            schedules.append((row, scope))
    for row, (number, scope, captions) in schedules:
        if sum(s[1][0] == number for s in schedules) != 1:
            continue
        narrative = list(_narrative_aliases(row, number, pages))
        if any(r is None for r in narrative) or not any(r['source'] == 'native_text' for r in narrative if r):
            continue
        yield row, number, scope, captions, [r for r in narrative if r is not None]


def cabinet_groups(items, records, logical_rows):
    """Yield proof and proposals for uniquely scoped, parentless cabinet rows."""
    for row, number, scope, captions, narrative in scoped_cabinet_rows(records):
        members = [*row['designation_blocks'], row['body']]
        work = []
        work_conflict = False
        for entry in logical_rows:
            if entry.get('item_kind') != 'work_row' or entry.get('scope') != 'project_total':
                continue
            desc = entry.get('description_raw') or ''
            if not re.match(r'Монтаж\s+', desc, re.I) or support_mentions(desc):
                continue
            key = _key(desc)
            if not key.startswith('МОНТАЖ' + _key(row['designation']) + 'ТОМ' + number + ')'):
                continue
            if (entry.get('status') != 'readable' or entry.get('quantity_raw') != row['qty']
                    or (entry.get('unit_raw') or '').lower().rstrip('.') != row['unit'].lower().rstrip('.')):
                work_conflict = True
            source = entry['evidence_source']
            indices = entry.get('native_block_indices' if source == 'native_text' else 'block_indices', ())
            work.extend(records[ref] for i in indices if (ref := f"p{entry['page']}:{source}:{i}") in records)
        def refs(values):
            return list(dict.fromkeys(r['evidence_id'] for r in values))

        member_refs = refs(members)
        alias_refs = set(refs([*members, *narrative, *captions, *work]))
        related = [i for i in items if i['entity_type'] == 'equipment' and i['field_key'] in _FIELDS
                   and set(i['evidence_refs']) <= alias_refs
                   and (set(i['evidence_refs']) <= set(member_refs) or re.search(
                       r'ВЩУ|НКУ-ЩУ|щит\s+уч[её]та', i['entity_label'], re.I))]
        if not any(i['field_key'] == 'equipment.mark' and _key(str(i['normalized_value'])) == _key(row['mark'])
                   for i in related):
            continue
        # A declared parent, even an unproven one, is not a document alias.
        if any(i['parent_entity_label'] for i in related):
            continue
        conflicts = {i['field_key'] for i in related if (
            i['field_key'] == 'equipment.mark' and _key(str(i['normalized_value'])) not in {_key(row['mark']), _key(row['designation'])} or
            i['field_key'] == 'equipment.quantity' and (str(i['normalized_value']) != row['qty'] or
                (i['unit'] and i['unit'].lower().rstrip('.') != row['unit'].lower().rstrip('.'))))}
        if work_conflict:
            conflicts.add('equipment.quantity')
        evidence = {r['evidence_id']: {'raw_text': r['text'], 'bbox_px': r['bbox_px']}
                    for r in [*members, *row['geometry'], *scope, *narrative, *captions, *work]}
        yield related, dict(mark=row['mark'], unit=row['unit'], quantity=row['qty'],
                            designation=row['designation'],
                            description=row['description'], volume=number,
                            member_refs=member_refs, quantity_ref=row['body']['evidence_id'],
                            work_refs=refs(work), caption_refs=refs(captions), narrative_refs=refs(narrative),
                            scope_refs=refs(scope), conflicts=sorted(conflicts), source_blocks=evidence,
                            original_proposals=related)


def individual_mount(schedule, records, admissions, primary):
    """Join a unique assignment endpoint to its adjacent installation scope."""
    from .support_identity import explicit_support_mentions, support_circuit_marks
    matches = []
    for ref in schedule['narrative_refs']:
        clause = records[ref]
        if clause['source'] != 'native_text' or len(re.findall(r'Монтаж\s+ВЩУ\b', clause['text'], re.I)) != 1:
            continue
        prior = records.get(f"p{clause['page']}:native_text:{clause['block_index']-1}")
        if not prior or not re.search(r'\bв\s+ЩУ\s+на\s+оп(?:оре|\.)\s*№?\s*\d', prior['text'], re.I):
            continue
        nums = explicit_support_mentions(prior['text'])
        if len(nums) != 1 or support_ranges(prior['text']):
            return None
        num, = nums
        if support_circuit_marks(prior['text'], num) != {primary}:
            return None
        for a in admissions:
            if a['parent_status']=='primary' and prior['evidence_id'] in a['evidence_refs'] and a['label']=='№'+num:
                matches.append((a['entity_id'], num, prior['evidence_id'], ref))
    if len(matches)!=1:
        return None
    entity, num, endpoint, narrative = matches[0]
    # A second independent installation table must name the execution and
    # count a single cabinet, not the materials or commissioning operations.
    pairs = []
    for ref, rec in records.items():
        if rec['source']!='native_text' or _key(rec['text'])!=_key(schedule['designation']):
            continue
        following = records.get(f"p{rec['page']}:native_text:{rec['block_index']+1}")
        if following and re.fullmatch(r'\d+ Монтаж шкафа ВЩУ на Ж/Б опоре ВЛ шт\.? 1', _flat(following['text']), re.I):
            pairs.append((ref, following['evidence_id']))
    if len(pairs)==1 and schedule['quantity']=='1':
        return dict(parent=entity, label='№'+num, refs=[endpoint,narrative,*pairs[0]])
    return None
