"""Admit a linear extent, not a wire specification or a purchase quantity.

A split native plan label identifies the entire section. The aligned work row
corroborates the operation and amount; its voltage group alone has no owner.
"""
from collections import defaultdict
from decimal import Decimal
import re

from ..ocr.extract import _native_blocks

_NUM = r'\d{1,8}(?:[.,]\d{1,4})?'
_V = r'(?:0[.,]4|6|10)'
_ST = r'[КС]?ТП\s*[-№]\s*\d+(?:/\d+)?'
_FEED = r'Л\s*\.?\s*\d+(?:/\d+)?'
_START = rf'РУ\s*[- ]?\s*(?P<v>{_V})\s*кВ\s+(?P<station>{_ST})'
_WIRE = r'СИП-\d+[Аа]?\s+\d+\s*[хx×]\s*\d+(?:[.,]\d+)?(?:\s*\+\s*\d+\s*[хx×]\s*\d+(?:[.,]\d+)?)*'
_CAPTION = re.compile(rf'Подвес провода (?P<wire>{_WIRE})\s*(?:мм\s*[²2])?\s*(?:от\s+)?{_START}'
                      rf'\s+(?P<feeder>{_FEED})\s+до (?:границы )?участка заявителя протяж[её]нностью', re.I)
_LENGTH = re.compile(rf'L\s*=\s*({_NUM})\s*(км|м)\.?', re.I)
_GROUP = re.compile(rf'Строительные работы ВЛ[ИЗ]?\s*[- ]?\s*({_V})\s*кВ', re.I)
_HEADER = ('№', 'п/п', 'Наименование', 'Ед.', 'изм.', 'Количество', 'Примечания')
_FIELD = 'length.wire_km'


def _flat(s):
    return ' '.join(s.split())


def _key(s):
    return re.sub(r'[\s.№-]', '', s.casefold())


def _decimal(s):
    return Decimal(s.replace(',', '.'))


def _km(num, unit):
    return _decimal(num) / (1000 if unit.casefold().rstrip('.') == 'м' else 1)


def _line_text(line):
    return ''.join(s['text'] for s in line['spans']).strip()


def _page_blocks(page, index):
    """Round-trip prepared references; MuPDF block numbers need not be list indices."""
    originals = _native_blocks(page)
    layouts = {b['number']: b for b in page.get_text('dict', flags=0)['blocks'] if b['type'] == 0}
    records = []
    for i, original in enumerate(originals):
        ref = f'p{page.number+1}:native_text:{i}'
        rec = index.get(ref)
        if not rec or rec['text'] != original['text'] or list(rec['box']) != original['bbox_pt']:
            return []
        layout = layouts.get(original['block_type'])
        if not layout or _flat(' '.join(_line_text(l) for l in layout['lines'])) != _flat(rec['text']):
            # Some MuPDF text flags change span glyphs or block numbering.
            # An unmatched block still participates as a competing box.
            layout = None
        records.append(dict(rec, layout=layout))
    return records


def _contains(outer, inner):
    return outer[0] <= inner[0] < inner[2] <= outer[2] and outer[1] <= inner[1] < inner[3] <= outer[3]


def _continuation(label, value):
    if not label['layout'] or not value['layout'] or not _contains(label['box'], value['box']):
        return False
    lines = label['layout']['lines']; tail = value['layout']['lines']
    if len(tail) != 1:
        return False
    u, v = lines[-1]['dir']
    if any(u*l['dir'][0] + v*l['dir'][1] < 0.999 for l in [*lines, *tail]):
        return False
    a = lines[-1]['spans'][0]; b = tail[0]['spans'][0]
    dx, dy = (b['origin'][k] - a['origin'][k] for k in (0, 1))
    # Immediately below the last baseline in the *rotated* text frame.
    return 0 < u*dy-v*dx <= 1.8*a['size'] and u*dx+v*dy >= 0


def _captions(blocks, routes):
    for label in blocks:
        m = _CAPTION.fullmatch(_flat(label['text']))
        if not m:
            continue
        voltage = _decimal(m['v'])
        owners = []
        for route in routes:
            start = re.fullmatch(_START, route.get('start') or '', re.I)
            if (start and route['kind'] == 'ВЛ' and Decimal(str(route['voltage'])) == voltage == _decimal(start['v'])
                    and _key(start['station']) == _key(m['station']) == _key(route['supply'])
                    and _key(route['feeder']) == _key(m['feeder']) and route.get('end') == 'граница участка заявителя'):
                owners.append(route)
        if len(owners) != 1 or owners[0].get('possible_overlap_ids'):
            continue
        # An axis-aligned envelope of diagonal text may include unrelated map
        # symbols. Competing dimensions, even malformed ones, must still veto.
        nested = [r for r in blocks if r is not label and _contains(label['box'], r['box'])
                  and re.search(r'\d|\bL\s*=', r['text'], re.I)]
        if len(nested) != 1:
            continue
        value, = nested
        length = _LENGTH.fullmatch(value['text'].strip())
        if not length or not _continuation(label, value) or any(
                r is not label and r is not value and _contains(r['box'], value['box']) for r in blocks):
            continue
        yield owners[0], voltage, m['wire'], _km(*length.groups()), [label['ref'], value['ref']]


def _cx(line):
    return (line['bbox'][0] + line['bbox'][2]) / 2


def _work_rows(blocks):
    titles = [r for r in blocks if _flat(r['text']).casefold() == 'ведомость объемов работ']
    headers = [r for r in blocks if r['layout'] and tuple(_line_text(l) for l in r['layout']['lines']) == _HEADER]
    groups = [r for r in blocks if _GROUP.fullmatch(_flat(r['text']))]
    if len(titles) != 1 or len(headers) != 1 or len(groups) != 1:
        return
    title, header, group = titles[0], headers[0], groups[0]
    if not (title['box'][3] < header['box'][1] < header['box'][3] < group['box'][1]):
        return
    group_match = _GROUP.fullmatch(_flat(group['text']))
    assert group_match is not None
    h = header['layout']['lines']; voltage = _decimal(group_match[1])
    for row in blocks:
        if not row['layout'] or row['box'][1] < group['box'][3]:
            continue
        lines = row['layout']['lines']
        if len(lines) != 4:
            continue
        pos, name, unit, qty = map(_line_text, lines)
        if not (re.fullmatch(r'\d+[.)]?', pos) and re.fullmatch(_NUM, qty) and unit.casefold() in ('м','м.','км','км.')):
            continue
        # All four cells share a baseline band; check position, unit and quantity
        # under their own headings, and keep the description inside its column.
        if max(l['bbox'][1] for l in lines) >= min(l['bbox'][3] for l in lines):
            continue
        if not all(h[j]['bbox'][0] <= _cx(lines[i]) <= h[j]['bbox'][2] for i,j in ((0,1),(2,4),(3,5))):
            continue
        if not (h[1]['bbox'][2] < lines[1]['bbox'][0] < lines[1]['bbox'][2] < h[4]['bbox'][0]):
            continue
        # Keep the source's damaged multiplication glyph literal. It is never
        # exported as a resolved mark; compare only the family and core sizes.
        match = re.fullmatch(r'Подвес провода (' + _WIRE.replace('[хx×]', '[хx×ģ]') + r')(?: с применением АГП)?', name, re.I)
        if match:
            yield voltage, match[1], _km(qty, unit), [r['ref'] for r in (title, header, group, row)]


def _wire_key(wire):
    return tuple(re.findall(r'СИП-\d+[Аа]?|\d+(?:[.,]\d+)?', wire.casefold().replace(',', '.'), re.I))


def attach_wire_extents(pdf, index, routes, notes):
    """Enrich existing route readings *after* preparing model requests (replay-safe)."""
    import pymupdf
    relevant = {r['page'] for r in index.values() if r['method'] == 'native_text'
                and ('подвес провода' in _flat(r['text']).casefold())}
    plans = defaultdict(list); rows = defaultdict(list)
    mark_conflicts = {n['owner_id']: n for n in notes if n.get('code') == 'route_wire_mark_conflict'}
    with pymupdf.open(pdf) as source:
        for n in sorted(relevant):
            blocks = _page_blocks(source[n-1], index)
            for owner, v, wire, km, refs in _captions(blocks, routes):
                plans[owner['id']].append((v, _wire_key(wire), km, refs))
                # The mark is in the caption itself, not the dimension or the voltage-only work row.
                note = mark_conflicts.get(owner['id'])
                label_ref = refs[0]
                if note is not None and label_ref not in note['refs']:
                    quote = 'Выноска плана: ' + index[label_ref]['text'].strip()
                    if len(note['text']) + len(quote) < 32000:
                        note['text'] += '\n' + quote
                        note['refs'].append(label_ref)
                    else:
                        notes.append(dict(owner=owner['name'], owner_id=owner['id'], text=quote,
                                          reason=note['reason'], refs=[label_ref]))
            for v, wire, km, refs in _work_rows(blocks):
                rows[v].append((_wire_key(wire), km, refs))
    for owner in routes:
        readings = plans.get(owner['id'])
        if not readings or _FIELD in owner.get('held_fields', []):
            continue
        v, wire, km, _ = readings[0]
        # A voltage-only work section cannot corroborate one of several lines.
        if sum(r['kind'] == 'ВЛ' and Decimal(str(r['voltage'])) == v for r in routes) != 1:
            continue
        work = rows[v]
        if not work:
            continue
        refs = list(dict.fromkeys(ref for *_, group in [*readings, *work] for ref in group))
        raw = '\n'.join(index[ref]['text'].strip() for ref in refs)
        if (km <= 0 or {(p[1],p[2]) for p in readings} != {(wire, km)}
                or len(work) != 1 or (work[0][0], work[0][1]) != (wire, km)
                or index[work[0][2][-1]]['page'] in {index[p[3][0]]['page'] for p in readings}):
            notes.append(dict(owner=owner['name'], text=raw, refs=refs,
                              reason='Выноска и отдельная ведомость не подтверждают однозначную протяжённость подвеса.'))
            continue
        owner['readings'].setdefault(_FIELD, []).append(dict(value=float(km), unit='км', raw=raw, refs=refs))
