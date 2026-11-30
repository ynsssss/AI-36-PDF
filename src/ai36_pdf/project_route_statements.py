"""Read explicit construction statements; publish only what every source agrees on.

A circuit exists only where one statement says it is being built and names both
ends of that circuit itself: ``строительство ВЛ <voltage> кВ ... от <начало>
до <конец>``.  The питающий пункт comes from the same phrase (feeder + ПС, or
РУ + ТП), and the near end must carry the same voltage as the line, so a 0,4 кВ
statement cannot be started from a 10 кВ busbar or from a pole span of a 10 кВ
line.

Never a circuit: a mixed heading, a heading that names several lines, prose, a
negative ("не предусматривается", "демонтаж"), an alternative ("или",
"вариант"), a phrase with two origins or two destinations, or a short first
line whose continuation carries a second ending. Negated wrapped statements
are consumed with a note so the legacy reader cannot re-admit their prefix.

A property is published only when every source agrees and the value is exact.
Agreement is never assumed to come from the parsed statements alone: every other
block that speaks about this circuit and no other (one voltage, one feeder,
one supply point, all matching) contributes its lengths and its ``от оп.`` pole to the
same test.  A disagreement, or an explicitly approximate ("ориентировочной
протяженностью") value, is withheld with one note per property that keeps every
reading and its page, instead of being resolved by majority, scope or a
neighbouring line's number.
"""
import hashlib
import re
from decimal import Decimal

_HEAD = re.compile(
    r'^(?:[▪•]|§|\d+[.)])?\s*строительство\s+(?:отп\.\s*)?'
    r'(?P<kind>ВЛ[ЗИ]?)\s*[- ]?\s*(?P<v>0[,.]4|6|10)\s*кВ\b', re.I)
# An approximate length is not an exact engineering value.
_QUAL = r'(?:(?:ориентировочн\w*|примерн\w*|около|приблизительн\w*)\s+|[≈~]\s*)'
_LENGTH = re.compile(
    rf'(?P<qual>{_QUAL})?'
    r'(?:протяж[её]нност\w*|длин\w*|L)\s*(?:трассы\s*)?[=:]?\s*(?:по\s+трассе\s*)?'
    rf'(?P<near>{_QUAL})?(?P<value>\d+(?:[,.]\d+)?)\s*(?P<unit>км|м)\b', re.I)
_MARK = re.compile(r'\bпроводом\s+марки\b(?:\s+(?!(?:от|до)\b)(?P<mark>[^;]+?))?(?=\s+(?:от|до)\b|$)', re.I)
# Recognize only complete readings in the supported source forms. In particular,
# neither a bare family nor narrative filler belongs in the engineering field.
_CROSS_SECTION = r'\d+[хx×]\d+(?:[,.]\d+)?'
_MARK_VALUE = re.compile(
    rf'(?:СИП(?:[-\s]?\d+[Аа]?)?\s+{_CROSS_SECTION}(?:\s*\+\s*{_CROSS_SECTION})*(?:\s*мм[2²])?'
    r'|ВЛЗ\s+\d+(?:[,.]\d+)?\s*мм[2²])', re.I)
# Начало участка: опора существующей/реконструируемой ВЛ либо РУ новой ТП.
_ORIGIN_POLE = re.compile(
    r'(?:(?P<q>существующ\w*|проектируем\w*)\s+)?(?:опоры|оп\.)\s*№?\s*(?P<pole>\d+)'
    r'(?:\s+ВЛ\s*(?P<ov>\d+(?:[,.]\d+)?)\s*кВ)?(?:\s+(?:ф|фидер)\s*\.?\s*(?P<fdr>\d+))?'
    r'(?:\s+ПС\s+(?P<sub>«[^»]+»|[А-ЯЁ][а-яё-]+))?$', re.I)
_ORIGIN_BUS = re.compile(
    r'РУ\s*(?P<v>0[,.]4|6|10)\s*кВ\s+(?P<tp>[КС]?ТП)\s*[- №]*\s*(?P<id>\d+)$', re.I)
# Конец участка: проектируемая ТП либо граница участка заявителя.
_END_TP = re.compile(
    r'(?:(?:проектируем\w*|нов\w*)\s+)?(?P<tp>[КС]?ТП)\s*(?:[-№]\s*(?P<id>\d+))?'
    r'(?:\s+на\s+\d+\s*кВА)?$', re.I)
_END_APP = re.compile(r'границ\w*\s+(?:участка\s+)?заявителя$', re.I)
_CIRCUIT = re.compile(r'(?P<feeder>(?:Л|линия)\s*\.?\s*№?\s*\d+(?:/\d+)?)$', re.I)
# Отрицание или альтернатива: участок не создаётся, строка остаётся обычному читателю.
_NEGATIVE = re.compile(r'\b(?:вариант\w*|альтернатив\w*|демонтаж\w*|не\s+предусматр\w*|или|либо)\b', re.I)
WRAPPED_NEGATION = re.compile(r'^\s*[,;:–—(\-]*\s*не\s+предусматр\w*\b', re.I)
NEGATED_WORK = 'В продолжении указано, что строительство не предусматривается; участок не создан.'
# Второе окончание на следующей строке — уже другой участок или выбор.
_COMPETE = re.compile(
    r'^\s*(?:[,/;]|[-–—(]*\s*(?:или\b|либо\b|вариант\w*\b|альтернатив\w*\b|'
    r'а\s+также\b|(?:и\s+)?(?:от|до)\b|и\s+(?:опор|КТП|СТП|РУ)))', re.I)
_BOUNDARY = re.compile(r'\bот\b|\bдо\b', re.I)
_VOLT = re.compile(r'\b(\d+(?:[,.]\d+)?)\s*кВ\b', re.I)
_NEAR_POLE = re.compile(r'\bот\s+(?:существующ\w*\s+|проектируем\w*\s+)?(?:оп\w*|оп)\.?\s*№?\s*(\d+)', re.I)
_FEEDER_REF = re.compile(r'\b(?P<kind>л(?:ини[яию])?|ф(?:идер[ау]?)?)\s*\.?\s*№?\s*(?P<num>\d+(?:/\d+)?)(?![\w/])', re.I)
_SUPPLY_REF = re.compile(
    r'\b(?:[КС]?ТП\s*[-–—№]*\s*\d+(?:/\d+)?|ПС\s+(?:«[^»]+»|[А-ЯЁ][а-яё-]+))(?![\w/])', re.I)
_FOREIGN_LINE = re.compile(r'\b(?:КЛ|КВЛ|ВКЛ)\s*[- ]?\s*\d', re.I)


def _norm(text):
    return re.sub(r'[.\s№-]', '', text.casefold().replace(',', '.'))


def _length_reading(hit):
    value = Decimal(hit['value'].replace(',', '.'))
    approx = bool(hit['qual'] or hit['near'])
    return {'value': value / (1000 if hit['unit'].lower() == 'м' else 1),
            'raw': ' '.join(hit[0].split()) if approx else f"{hit['value']} {hit['unit']}",
            'approx': approx}


def _feeder_key(hit):
    return hit['kind'][0].casefold(), hit['num']


def _supply_key(text):
    return _norm(text.replace('–', '-').replace('—', '-'))


def next_text(lines, start):
    return next(((i, lines[i]) for i in range(start, len(lines)) if lines[i].strip()), (len(lines), ''))


def _parse(text, *, distinct_sections=False):
    """One explicit statement -> record, or None when the phrase is not one."""
    head = _HEAD.match(text)
    if not head or _NEGATIVE.search(text):
        return None
    rest = text[head.end():]
    length = None
    hit = _LENGTH.search(rest)
    if hit:
        length = _length_reading(hit)
        if length['value'] <= 0:
            return None
        rest = rest[:hit.start()] + ' ' + rest[hit.end():]
    mark = mark_note = None
    hit = _MARK.search(rest)
    if hit:
        raw = (hit['mark'] or '').strip(' .,')
        if _FEEDER_REF.search(raw) or _SUPPLY_REF.search(raw) or _VOLT.search(raw):
            return None  # never erase a competing owner by calling it a mark
        if _MARK_VALUE.fullmatch(raw):
            mark = {'value': ' '.join(raw.split()), 'raw': raw}
        else:
            mark_note = hit[0].strip(' .,')
        rest = rest[:hit.start()] + ' ' + rest[hit.end():]
    rest = ' '.join(rest.split()).strip(' .,;')
    # Exactly one origin before exactly one destination.  Two origins or two
    # destinations are two different circuits, never a prefix to guess from.
    if [m[0].casefold() for m in _BOUNDARY.finditer(rest)] != ['от', 'до']:
        return None
    prefix, origin, end = (p.strip(' .,;') for p in _BOUNDARY.split(rest))
    circuit = None
    if prefix:
        circuit = _CIRCUIT.fullmatch(prefix)
        if not circuit:
            return None
        circuit = circuit['feeder']
    voltage = float(head['v'].replace(',', '.'))
    kind = head['kind'].upper()
    works = f'Строительство {kind} {head["v"]} кВ'
    if _END_APP.fullmatch(end):
        bus = _ORIGIN_BUS.fullmatch(origin)
        # От РУ проектируемой ТП с обозначенной линией: питающий пункт назван здесь же.
        if not bus or not circuit:
            return None
        # Шина другого напряжения не питает эту линию.
        if float(bus['v'].replace(',', '.')) != voltage:
            return None
        supply = f'{bus["tp"].upper()}-{bus["id"]}'
        return {'key': ('ВЛ', voltage, _norm(circuit), _norm(supply), 'app'),
                'kind': kind, 'voltage': voltage, 'feeder': circuit, 'supply': supply,
                'works': works, 'start': f'РУ {bus["v"]} кВ {supply}', 'end': 'граница участка заявителя',
                'dest_name': 'границы участка заявителя', 'dest_id': None,
                'pole': None, 'pole_no': None, 'length': length, 'mark': mark, 'mark_note': mark_note}
    tp = _END_TP.fullmatch(end)
    if not tp:
        return None
    pole = _ORIGIN_POLE.fullmatch(origin)
    if not pole:
        return None
    # Без названного фидера и ПС владелец участка не установлен: не угадываем.
    if not pole['fdr'] or not pole['sub']:
        return None
    # Опора линии другого напряжения не является началом этого участка.
    if pole['ov'] and float(pole['ov'].replace(',', '.')) != voltage:
        return None
    feeder = f'ф.{pole["fdr"]}'
    supply = f'ПС {pole["sub"]}'
    station = tp['tp'].upper() + (f" №{tp['id']}" if tp['id'] and distinct_sections else '')
    key = ('ВЛ', voltage, _norm(feeder), _norm(supply), _norm(tp['tp']))
    if distinct_sections:
        key += (tp['id'],)
    return {'key': key,
            'kind': kind, 'voltage': voltage, 'feeder': feeder, 'supply': supply,
            'works': works, 'start': None, 'end': f'проектируемая {station}',
            'dest_name': f'проектируемой {station}', 'dest_id': tp['id'],
            'pole': ' '.join(x for x in (pole['q'], f'опоры №{pole["pole"]}') if x),
            'pole_no': pole['pole'], 'length': length, 'mark': mark, 'mark_note': mark_note}


def _signature(record):
    return (record['key'], record['dest_id'],
            record['length'] and (record['length']['value'], record['length']['approx']),
            record['mark'] and record['mark']['value'], record['pole_no'])


def _statements(sources, native_pages, *, distinct_sections=False):
    """Accepted statements and the source lines they own."""
    statements, notes, consumed = [], [], set()
    for ref, rec in sources.items():
        # OCR of a page that already carries native text would double-count the
        # same statement and turn one disputed value into a fake majority.
        if rec.get('method') == 'ocr' and rec.get('page') in native_pages:
            continue
        lines = (rec.get('clause') or rec.get('text') or '').splitlines()
        for i, line in enumerate(lines):
            if not _HEAD.match(' '.join(line.split())):
                continue
            found = []
            for n in range(1, min(4, len(lines) - i) + 1):
                if not lines[i + n - 1].strip():
                    continue
                text = ' '.join(' '.join(lines[i:i + n]).split())
                record = _parse(text, distinct_sections=distinct_sections)
                if record:
                    found.append((n, text, record))
            if not found:
                continue
            n, text, record = found[-1]
            after_i, after = next_text(lines, i + n)
            if WRAPPED_NEGATION.match(after):
                notes.append({'owner': 'Проект', 'text': '\n'.join(lines[i:after_i+1]),
                              'reason': NEGATED_WORK, 'refs': [ref]})
                consumed.update((ref, k) for k in range(i, after_i+1))
                continue
            # Two readings of the same lines (short prefix vs full sentence) mean
            # the boundary is unclear: no circuit from a partial match.
            if len({_signature(r) for _, _, r in found}) > 1:
                continue
            if _COMPETE.match(after):
                continue
            record.update(ref=ref, line=i, span=n, clause=text)
            if not any(s['ref'] == ref and s['clause'] == text for s in statements):
                statements.append(record)
            consumed.update((ref, i + k) for k in range(n))
    return statements, notes, consumed


def _claims(sources, native_pages, entity):
    """Lengths and starting poles stated for this circuit outside the statements.

    Only a block that speaks about this circuit and no other one contributes: one
    voltage (this one), its feeder token and its supply token.  A block that also
    mentions another owner or voltage is skipped instead of being split by
    proximity. The explicit statements contribute their own readings separately.
    """
    out = []
    feeder = _feeder_key(_FEEDER_REF.fullmatch(entity['feeder']))
    supply = _supply_key(entity['supply'])
    for ref, rec in sources.items():
        if rec.get('method') == 'ocr' and rec.get('page') in native_pages:
            continue
        text = rec.get('clause') or rec.get('text') or ''
        volts = {float(v.replace(',', '.')) for v in _VOLT.findall(text)}
        if volts != {entity['voltage']} or _NEGATIVE.search(text) or _FOREIGN_LINE.search(text):
            continue
        if ({_feeder_key(m) for m in _FEEDER_REF.finditer(text)} != {feeder}
                or {_supply_key(m[0]) for m in _SUPPLY_REF.finditer(text)} != {supply}):
            continue
        for hit in _LENGTH.finditer(text):
            out.append(dict(_length_reading(hit), field='length', refs=[ref]))
        poles = _NEAR_POLE.findall(text)
        if len(poles) == 1:
            out.append({'field': 'pole', 'value': poles[0], 'raw': f'опоры №{poles[0]}',
                        'approx': False, 'refs': [ref]})
    return out


def _withhold(owner, readings, reason):
    merged = {}
    for reading in readings:
        kept = merged.setdefault(reading['raw'], {'raw': reading['raw'], 'refs': []})
        kept['refs'].extend(ref for ref in reading['refs'] if ref not in kept['refs'])
    return {'owner': owner, 'text': '; '.join(merged), 'reason': reason,
            'refs': list(dict.fromkeys(ref for r in merged.values() for ref in r['refs']))}


def statement_routes(digest, sources, *, distinct_sections=False):
    """Return (entities, notes, consumed_lines) for explicit construction statements."""
    native_pages = {rec.get('page') for rec in sources.values() if rec.get('method') == 'native_text'}
    statements, notes, consumed = _statements(sources, native_pages, distinct_sections=distinct_sections)
    groups = {}
    for record in statements:
        groups.setdefault(record['key'], []).append(record)
    routes, by_destination = [], {}
    for key, records in groups.items():
        # Один и тот же фидер может питать разные проектируемые ТП; разные номера
        # в конце участка означают два участка, а не один с неясным концом.
        volts = f'{records[0]["voltage"]:g}'.replace('.', ',')
        name = (f'Строительство {records[0]["kind"]} {volts} кВ '
                f'{records[0]["feeder"]} от {records[0]["supply"]} до {records[0]["dest_name"]}')
        refs = list(dict.fromkeys(r['ref'] for r in records))
        endpoints = {r['dest_id'] for r in records if r['dest_id']}
        if len(endpoints) > 1:  # legacy project-book preserves its existing contract
            notes.append({'owner': name, 'text': '; '.join(sorted(endpoints)),
                          'reason': 'Разные проектируемые ТП названы концом одного участка; участок не создан.',
                          'refs': refs})
            continue
        entity_id = 'route:' + hashlib.sha256(repr((digest, 'explicit_statement', key)).encode()).hexdigest()[:20]
        readings, start, held_fields = {}, None, []
        # A feeder-wide source cannot decide which of several work sections it describes.
        if not distinct_sections or (sum(k[:4] == key[:4] for k in groups) == 1 and records[0]['dest_id'] is None):
            claims = _claims(sources, native_pages, records[0])
        else:
            claims = []
        lengths = [{'value': r['length']['value'], 'raw': r['length']['raw'],
                    'approx': r['length']['approx'], 'refs': [r['ref']]}
                   for r in records if r['length']]
        # Context cannot supply a measurement missing from the work statement.
        if lengths:
            lengths += [claim for claim in claims if claim['field'] == 'length']
        if lengths and len({r['value'] for r in lengths}) > 1:
            held_fields.append('length.route_km')
            notes.append(_withhold(name, lengths,
                                   'Разные источники указывают разную протяжённость участка; значение не присвоено.'))
        elif lengths and any(r['approx'] for r in lengths):
            held_fields.append('length.route_km')
            notes.append(_withhold(name, lengths,
                                   'Протяжённость указана как ориентировочная; точное значение не присвоено.'))
        elif lengths:
            readings['length.route_km'] = [{'value': float(lengths[0]['value']), 'unit': 'км',
                                            'raw': lengths[0]['raw'],
                                            'refs': list(dict.fromkeys(x for r in lengths for x in r['refs']))}]
        marks = [{'value': r['mark']['value'], 'raw': r['mark']['raw'], 'refs': [r['ref']]}
                 for r in records if r['mark']]
        unadmitted = [{'raw': r['mark_note'], 'refs': [r['ref']]} for r in records if r['mark_note']]
        if unadmitted:
            notes.append(_withhold(name, unadmitted,
                                   'Полная марка провода не установлена по этому чтению.'))
        if marks and len({_norm(m['value']) for m in marks}) > 1:
            held_fields.append('conductor.mark')
            note = _withhold(name, marks, 'Разные источники указывают разные марки провода; марка не присвоена.')
            notes.append(dict(note, code='route_wire_mark_conflict', owner_id=entity_id))
        elif marks:
            readings['conductor.mark'] = [{'value': marks[0]['value'], 'unit': None,
                                          'raw': marks[0]['raw'],
                                          'refs': list(dict.fromkeys(x for m in marks for x in m['refs']))}]
        starts = [{'value': r['pole_no'] or r['start'], 'raw': r['pole'] or r['start'],
                   'refs': [r['ref']]} for r in records]
        starts += [claim for claim in claims if claim['field'] == 'pole']
        if len({_norm(str(s['value'])) for s in starts}) > 1:
            notes.append(_withhold(name, starts,
                                   'Разные источники указывают разную опору начала участка; начало не присвоено.'))
        elif starts:
            start = next((r['start'] for r in records if r['start']), None)
            if start is None:
                start = f'оп.{records[0]["pole_no"]}'
        entity = {'id': entity_id,
                  'name': name, 'kind': 'ВЛ', 'voltage': records[0]['voltage'],
                  'feeder': records[0]['feeder'], 'supply': records[0]['supply'],
                  'sheet': 'ВЛ-0,4кВ' if records[0]['voltage'] == 0.4 else 'ВЛ-6-10кВ',
                  'works': list(dict.fromkeys(r['works'] for r in records)), 'refs': refs,
                  'readings': readings, 'scope': 'explicit_statement', 'start': start,
                  'end': records[0]['end'],
                  'source_clauses': list(dict.fromkeys(r['clause'] for r in records)),
                  'source_spans': [{'ref': r['ref'], 'start_line': r['line'],
                                    'end_line_exclusive': r['line'] + r['span']} for r in records]}
        if distinct_sections:
            entity['held_fields'] = held_fields
            entity['destination_id'] = records[0]['dest_id']
            if key[-1] != 'app':
                # Same supply, feeder, voltage and destination type; a number
                # missing from one statement is not proof of another section.
                by_destination.setdefault(key[:5], []).append((entity, records))
        routes.append(entity)
    for group in by_destination.values():
        unnumbered = next(((r, rs) for r, rs in group if r['destination_id'] is None), None)
        if not unnumbered or len(group) == 1:
            continue
        first, first_records = unnumbered
        # Compare each pair on its original readings, not on what survived the
        # per-route gates. An approximate length can still contradict an exact one.
        for other, other_records in group:
            if other is first:
                continue
            first.setdefault('possible_overlap_ids', []).append(other['id'])
            other['possible_overlap_ids'] = [first['id']]
            pole_sets = [{record['pole_no'] for record in rs} for rs in (first_records, other_records)]
            if pole_sets[0] != pole_sets[1]:
                first['start'] = other['start'] = None
            for field, key in (('length.route_km','length'), ('conductor.mark','mark')):
                left, right = ({record[key]['value'] for record in rs if record[key]}
                               for rs in (first_records, other_records))
                if not left or not right:
                    continue
                if left == right:
                    # Keep both source clauses, not two numerical lengths for
                    # a possible duplicate of the numbered section.
                    if field == 'length.route_km' and other['readings'].get(field):
                        first['readings'].pop(field, None)
                        if field not in first['held_fields']:
                            first['held_fields'].append(field)
                    continue
                readings = [dict(record[key], refs=[record['ref']])
                            for record in first_records + other_records if record[key]]
                notes.append(_withhold(first['feeder'], readings,
                    'Есть именованный и безымянный конец одного фидера; разные чтения сохранены без присвоения участкам.'))
                for route in (first, other):
                    route['readings'].pop(field, None)
                    if field not in route['held_fields']:
                        route['held_fields'].append(field)
    return routes, notes, consumed
