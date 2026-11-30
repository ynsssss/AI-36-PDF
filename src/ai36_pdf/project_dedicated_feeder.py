"""Read the conductor specified in a complete, named dedicated-feeder work item.

The repeated unnumbered station type in «от СТП» is not a second supply. Do
not generalize that exception to arbitrary clauses or extract an installed or
route length from an assignment. Damaged OCR circuit labels cannot authorize it.
"""
from collections import defaultdict
from decimal import Decimal
import re

from .rules import normalize_wire_mark


_LV = r'ВЛ\s+0[,.]4\s*кВ'
_CIRCUIT = _LV + r'\s+(?P<line>Л\.?\s*\d+)\s+(?P<station>(?P<kind>[СК]ТП)\s*[-№]\s*\d+)'
_TITLE = re.compile(r'Строительство ' + _CIRCUIT, re.I)
_SCOPE_TITLE = re.compile(r'Строительств[оа] ' + _CIRCUIT, re.I)
_CORE = r'[1-9]\d*\s*[хx×]\s*[1-9]\d*(?:[.,]\d+)?'
_MARK = rf'СИП-?[124]А?\s+{_CORE}(?:\s*\+\s*{_CORE})*'
_MARK_OPTIONS = rf'{_MARK}(?:\s+(?:или|либо)\s+{_MARK})*'
_DISTANCE = r'(?P<number>\d+(?:[.,]\d+)?)\s*(?P<unit>км|м|M)'
_TAIL = re.compile(r'отдельным фидером от (?P<kind>[СК]ТП) до (?:границы )?участка заявителя '
                   rf'протяж[её]нностью {_DISTANCE}\s*\((?P<mark>{_MARK_OPTIONS})(?: Ж/Б)?\)\.?'
                   rf'(?:\s+(?P<alternative>(?:или|либо)\s+{_MARK_OPTIONS})\.?)?', re.I)
_FIELD = 'conductor.mark'
_ASSIGNMENT = re.compile(r'задание на проектирование(?: объекта)?', re.I)
# This form identifies the assignment by its origin. The origin is not a
# second new line, and the quoted conductor and distance are not as-built facts.
_FROM_POLE = re.compile(rf'Строительств[оа] {_LV} (?:проводом марки {_MARK}(?: мм[2²])? )?'
                        rf'от опоры №\s*\d+(?:/\d+)? {_CIRCUIT}'
                        rf'(?:,? (?:ориентировочной )?протяж[её]нностью {_DISTANCE})?\.?', re.I)
_DESIGN = re.compile(r'(?:\d+[.)]\s*)?Строительство ВЛ\s+0[,.]4\s*кВ\s+'
                     r'(?:Л|/)\.?\s*(?P<num>\d+)\s+(?P<station>(?P<kind>[СК]ТП)\s*[-№]\s*\d+) '
                     r'отдельным фид(?:е|бе)ром (?:от|om) (?P=kind) (?:до|do) (?:границы )?участка '
                     rf'заявителя проводом марки \((?P<mark>{_MARK})\) протяж[её]н{{1,2}}остью '
                     rf'(?:L\s*=|\[\s*=)\s*{_DISTANCE}\.?', re.I)


def _key(line, station):
    return tuple(re.sub(r'[.\s№-]+', '', s.casefold()) for s in (line, station))


def _assigned_mark(raw):
    if not raw or not re.fullmatch(_MARK, raw, re.I):
        return None
    compact = re.sub(r'\s*([+хx×])\s*', r'\1', raw, flags=re.I)
    value = normalize_wire_mark(compact).normalized_mark
    if value.startswith(('СИП-1','СИП-2')):
        # ГОСТ 31946-2012 §§4.1, 4.4, 4.7: the second group is the
        # single load-bearing neutral. Use its nominal series only to veto,
        # never to repair an unreadable digit or invent a missing core.
        groups = value.split('+')
        if len(groups)<2 or not re.fullmatch(r'1х(?:25|35|50|54[.,]6|70|95)',groups[1]):
            return None
    return value


def _pages(index, methods):
    pages = defaultdict(list)
    for ref, rec in index.items():
        if rec['method'] in methods and rec.get('box'):
            pages[rec['page'],rec['method']].append((ref, rec))
    for blocks in pages.values():
        blocks.sort(key=lambda p: (p[1]['box'][1], p[1]['box'][0]))
        yield blocks


def _assignment_sections(index, title_pattern=_TITLE):
    for blocks in _pages(index, {'native_text'}):
        lines = [(ref, s.strip()) for ref, b in blocks for s in b['text'].splitlines() if s.strip()]
        heading = [i for i, (_, b) in enumerate(blocks) if _ASSIGNMENT.fullmatch(' '.join(b['text'].split()))]
        if len(heading) != 1:
            continue
        heading_ref = blocks[heading[0]][0]
        titles = [(i, m) for i, (_, s) in enumerate(lines) if (m:=title_pattern.fullmatch(s))]
        sections = [i for i, (_, s) in enumerate(lines) if s.casefold() == 'строительно-монтажные работы:']
        if len(titles) != 1 or len(sections) != 1:
            continue
        (t, title), start = titles[0], sections[0]
        if not title or not any(ref == heading_ref for ref, _ in lines[:t]) or not t < start:
            continue
        # Require explicit delimiters on both sides. Never accept the first
        # line of a wrapped alternative, or borrow a mark from the next bullet.
        end = next((i for i in range(start+1,len(lines)) if re.fullmatch(r'\d+[.)]', lines[i][1])), len(lines))
        bounds = [i for i in range(start+1,end) if lines[i][1] in ('§','▪','•')]
        if end < len(lines):
            bounds.append(end)
        yield lines, title, heading_ref, lines[t][0], start, end, bounds


def _assignment_items(index):
    for lines, title, heading_ref, title_ref, start, _, bounds in _assignment_sections(index):
        for a, b in zip(bounds, bounds[1:]):
            part = lines[a+1:b]
            text = ' '.join(s for _,s in part)
            subject = _TITLE.match(text)
            if not subject or _key(*subject.group('line','station')) != _key(*title.group('line','station')):
                continue
            tail = text[subject.end():].strip()
            if 'отдельным фидером' not in tail.casefold():
                continue
            reading = _TAIL.fullmatch(tail)
            mark = None
            if reading and reading['kind'].casefold() == title['kind'].casefold():
                mark = ' '.join(filter(None,reading.group('mark','alternative')))
            refs = list(dict.fromkeys([heading_ref, title_ref, lines[start][0], *(r for r,_ in part)]))
            yield _key(*title.group('line','station')), title_ref, refs, part[0], text, mark


def _tep_reference(rec, blocks):
    """The first TEP row names an assignment and gives its identifier, not its work scope."""
    box = rec.get('box')
    if not box or rec['text'].strip().casefold() != 'задание на проектирование': return False
    above = {b['text'].strip().casefold().rstrip(',') for _,b in blocks if b['box'][3] < box[1]}
    if not {'наименование характеристики','показатель характеристики'} <= above: return False
    return any(re.fullmatch(r'\d{4}/[А-ЯЁ]+/(?:\d+/)?[А-ЯЁ]?\d+', b['text'].strip(), re.I)
               and b['box'][0]>box[2] and min(box[3],b['box'][3])>max(box[1],b['box'][1]) for _,b in blocks)


def _work_anchor(text, title):
    key = _key(*title.group('line','station'))
    origin = _FROM_POLE.fullmatch(text)
    if origin:
        return _key(*origin.group('line','station')) == key
    subject = _TITLE.match(text)
    if not subject or _key(*subject.group('line','station')) != key:
        return False
    tail = _TAIL.fullmatch(text[subject.end():].strip())
    return bool(tail and not tail['alternative'] and re.fullmatch(_MARK,tail['mark'],re.I)
                and tail['kind'].casefold()==title['kind'].casefold())


def assignment_work_scope(routes, index):
    """Return a whole assignment quotation and a proven line-header anchor, not a route measurement."""
    headings = {ref for ref,b in index.items() if _ASSIGNMENT.fullmatch(' '.join(b['text'].split()))}
    if not headings:
        return None
    for blocks in _pages(index, {'native_text','ocr'}):
        headings.difference_update(ref for ref,b in blocks if ref in headings and _tep_reference(b,blocks))
    readings = []
    for lines, title, heading_ref, title_ref, start, end, bounds in _assignment_sections(index,_SCOPE_TITLE):
        # A closed list on one page. Never call a prefix of item 9 the whole scope.
        numbers = [s for _,s in lines[:start] if re.fullmatch(r'\d+[.)]', s)]
        if (not numbers or numbers[-1].rstrip('.)') != '9' or not bounds or bounds[0] != start+1 or end+1 >= len(lines)
                or not re.fullmatch(r'Особые (?:требования и )?условия:', lines[end+1][1], re.I)):
            return None
        items = [' '.join(s for _,s in lines[a+1:b]) for a,b in zip(bounds,bounds[1:])]
        if not items or not all(items) or not _work_anchor(items[0],title):
            return None
        # Keep every ancillary work item verbatim, not just a support type.
        # Multiple line works or alternatives need their own placement decision.
        if any(re.search(r'\b(?:Строительств[оа]|реконструкци[яию]|прокладк[аи])\s+(?:участка\s+)?(?:ВЛ[ИЗ]?|КЛ)\b'
                         r'|\b(?:[ЛФ]\.?\s*№?\s*\d+|[СК]?ТП\s*[-№]?\s*\d+|или|либо|вариант\w*)\b', s, re.I)
               for s in items[1:]):
            return None
        key = _key(*title.group('line','station'))
        matches = [r for r in routes if r['sheet']=='ВЛ-0,4кВ' and _key(r['feeder'],r['supply'])==key]
        if len(matches)!=1 or title_ref not in matches[0]['refs'] or matches[0].get('possible_overlap_ids'):
            return None
        refs = [heading_ref,title_ref,*(r for r,_ in lines[start:end+2])]
        readings.append((matches[0]['id'], '\n'.join(items), refs))
    if {rs[0] for _,_,rs in readings} != headings or len({(r,s) for r,s,_ in readings}) != 1:
        return None  # a second, partial or different assignment is not corroboration
    route, text, _ = readings[0]
    return route, text, list(dict.fromkeys(r for _,_,rs in readings for r in rs))


def _design_vetoes(index):
    """Possible disagreements only: even a damaged feeder prefix cannot confirm a mark."""
    for blocks in _pages(index, {'native_text','ocr'}):
        lines = [(ref, s.strip(), b['box']) for ref,b in blocks for s in b['text'].splitlines() if s.strip()]
        for i,(ref,text,box) in enumerate(lines):
            if not re.match(r'(?:\d+[.)]\s*)?Строительство ВЛ\b', text, re.I):
                continue
            refs = [ref]
            for j in range(i,min(i+4,len(lines))):
                if j > i:
                    r, s, nxt = lines[j]
                    if r != refs[-1] and (nxt[1] < box[1] or nxt[1]-box[3] > 2*(nxt[3]-nxt[1])
                                          or min(box[2],nxt[2]) <= max(box[0],nxt[0])):
                        break
                    text += ' ' + s
                    refs.append(r)
                    box = nxt
                m = _DESIGN.fullmatch(text)
                if m:
                    yield _key('Л.'+m['num'],m['station']), _assigned_mark(m['mark']), text, refs, _metres(m)
                    break


def _metres(match):
    return Decimal(match['number'].replace(',','.')) * (1000 if match['unit'].casefold()=='км' else 1)


def _length_note(owner, items, designs):
    assigned = [(m,text,refs) for _,refs,_,text,mark in items if mark and (m:=_TAIL.search(text))]
    if not assigned or not designs: return None
    lengths = {_metres(m) for m,_,_ in assigned}
    if len(lengths)!=1 or all(d in lengths for _,_,_,d in designs): return None
    rows = [('По заданию: ',text,refs) for _,text,refs in assigned]
    rows.extend(('Чтение проектного описания: ',text,refs) for _,text,refs,_ in designs)
    return dict(owner=owner['name'],owner_id=owner['id'],code='dedicated_feeder_length_disagreement',
                text='\n'.join(dict.fromkeys(label+text for label,text,_ in rows)),
                refs=list(dict.fromkeys(ref for _,_,rs in rows for ref in rs)),
                reason='Указаны разные протяжённости; требуется сверка задания и проектного описания. Итоговая длина из этих чтений не выбрана.')


def _replace_supply_warning(notes, owner, first, text, refs, reason):
    ref, line = first
    for n in notes:
        if (n['refs']==[ref] and n['text']==line and
                n['reason'].startswith('Питающий пункт не определён однозначно')):
            n.update(owner=owner['name'], text=text, refs=refs, reason=reason)


def attach_dedicated_marks(routes, index, notes):
    groups = defaultdict(list)
    for key, title_ref, refs, first, text, mark in _assignment_items(index):
        groups[key].append((title_ref, refs, first, text, mark))
    if not groups:
        return
    vetoes = defaultdict(list)
    for key, mark, text, refs, distance in _design_vetoes(index):
        vetoes[key].append((mark,text,refs,distance))
    for key, items in groups.items():
        owners = [r for r in routes if r['sheet'] == 'ВЛ-0,4кВ' and _key(r['feeder'],r['supply']) == key]
        if len(owners) != 1:
            continue
        owner, = owners
        if owner.get('possible_overlap_ids') or _FIELD in owner.get('held_fields', []):
            continue
        if any(i[0] not in owner['refs'] for i in items):
            continue
        readings = owner['readings'].get(_FIELD, [])
        refs = list(dict.fromkeys(r for _, rs, *_ in items for r in rs))
        raw = '\n'.join(dict.fromkeys(i[3] for i in items))
        values = {_assigned_mark(i[4]) for i in items}
        note = _length_note(owner, items, vetoes[key])
        if note: notes.append(note)
        values.update(mark for mark,_,_,_ in vetoes[key])
        values.update(_assigned_mark(v['value']) for v in readings)
        held = None in values or len(values)!=1
        reason = ('Для отдельного фидера нет единственной полной марки; значение не выбрано.' if held else
                  'Марка основного провода указана в задании. Протяжённость по заданию не принята за итоговую длину.')
        for _, rs, first, text, literal in items:
            if literal:  # same station type and explicit endpoint, even for alternative marks
                _replace_supply_warning(notes,owner,first,text,rs,reason)
        for _,text,rs,_ in vetoes[key]:
            if held:
                raw += '\n' + text
                refs.extend(r for r in rs if r not in refs)
            first = index[rs[0]]
            if first['method']=='native_text' and _TITLE.match(re.sub(r'^\d+[.)]\s*','',text)):
                for line in first['text'].splitlines():
                    if text==line.strip() or text.startswith(line.strip()+' '):
                        _replace_supply_warning(notes,owner,(rs[0],line.strip()),text,rs,
                                                'Проектное описание относится к указанному отдельному фидеру.')
        if held:
            notes.append(dict(owner=owner['name'], text='\n'.join([raw, *(v['raw'] for v in readings)]),
                              refs=list(dict.fromkeys([*refs, *(r for v in readings for r in v['refs'])])),
                              reason=reason))
            owner['readings'].pop(_FIELD, None)
            owner.setdefault('held_fields', []).append(_FIELD)
            continue
        value, = values
        for prior in readings:
            prior['value'] = value  # formatting only; the raw citation remains untouched
        owner['readings'].setdefault(_FIELD, []).append(dict(value=value, unit=None, raw=raw, refs=refs))
