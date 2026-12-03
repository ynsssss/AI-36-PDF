"""Read engineering facts from prepared PDF layout without performing I/O.

Composite blocks keep their original block citation, never fabricated cell boxes.
Unbound quantities describe the table or construction, not a feeder inferred
from voltage. The parser does not resolve conflicting readings or export them.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
import math
import re

from . import connection_power


_NUM = r'[0-9]+(?:\s*[.,]\s*[0-9]+)?'
_LINE = rf'(?P<kind>ВЛ[ЗИ3]?|КЛ)\s*[-–—]?\s*(?P<voltage>{_NUM})\s*кВ\b'
_STATION = r'(?:СТП|КТП|ТП)'
_STATION_NUMBER = r'[0-9]+(?:/[0-9]+)?'
_STATION_START = re.compile(
    rf'^\s*(?:[▪•]|\d+[.)])?\s*(?:установка|монтаж|проектируемая)\s+(?:проектируемой\s+)?(?P<kind>{_STATION})\b', re.I)
_STATION_STOP = re.compile(r'\b(?:не\s+предусмотр\w*|не\s+требуется|или|либо|демонтаж\w*|существующ\w*)\b', re.I)
_TITLE_TEP = re.compile(r'(?:таблица\s+\d+\s*[.:-]?\s*)?(?:(?:основные\s+)?технико[-– ]экономические\s+показатели(?:\s+объекта|\s+проекта)?|ТЭП)\s*[:.]?', re.I)
_TITLE_LEDGER = re.compile(r'(?:сводная\s+)?ведомость опор\s*[:.]?', re.I)
_TEP_HEADER = re.compile(r'(?:№|N)\s*п\s*/\s*п\.?\s+наименование(?:\s+(?:характеристики|показателя))?\s+(?P<columns>.+)', re.I)
_UNIT_HEADER = r'(?:единица\s+измерения|ед\.?\s*изм\.?)'
_QTY_HEADER = r'(?:кол\s*[-–]?\s*во|кол\.?|количество|значение)'
_LEDGER_HEADER = re.compile(r'(?:№|N)\s*опор\s+тип\s+опоры,?\s+(?:лист\s+типового\s+проекта\s+)?наименование\s+кол\.?', re.I)
_LEDGER_TOTAL = re.compile(r'всего\s+опор\s*:?\s*(\d+)', re.I)
_POS = re.compile(r'\d+[.)]?')
_UNIT = re.compile(r'(?:км|м|шт|кв|ква|квт)\.?', re.I)
_LENGTH = re.compile(rf'^строительная\s+длина\s+(?P<label>{_LINE}.*)$', re.I)
_SUPPORT = re.compile(rf'^(?:установка\s+)?(?P<type>(?:одно|двух|тр[её]х|четыр[её]х)стоечных)\s+опор\s+(?P<label>(?:{_LINE}|{_NUM}\s*кВ\b).*)$', re.I)
_CONDUCTOR = re.compile(r'^провод\s+(?:марки\s+)?(?P<mark>\S.+?)(?:\s+(?P<condition>в\s+\d+\s+нитк\w*))?$', re.I)
_BAD_CONDUCTOR_GLYPH = re.compile(r'(?<=\d)\s*[^\W\d_A-Za-zА-Яа-яЁё]\s*(?=\d)|[\ufffd\ue000-\uf8ff]')
_LIST = re.compile(r'\d+(?:\s*,\s*\d+)*')
_MARK = re.compile(r'[А-ЯЁA-Z][А-ЯЁA-Z0-9-]*\d[А-ЯЁA-Z0-9*.-]*(?:\s+\d+\s*°)?', re.I)
_ANGLE_SUFFIX = re.compile(r'\s+(\d+)\s*°$')
_POST_PREFIXES = {'одно': 1, 'двух': 2, 'трех': 3, 'четырех': 4}
_ROMAN_DISTRICT = {'i': 1, 'ii': 2, 'iii': 3, 'iv': 4}
_DISTRICT_PAIR = re.compile(
    r'\b(?P<a>[IVX]+|\d)\s*(?:район|радон)\s+по\s+(?P<a_dir>ветру|голол[её]ду)'
    r'\s*[,;]?\s*(?P<b>[IVX]+|\d)\s*(?:(?:район|радон)\s+)?по\s+(?P<b_dir>ветру|голол[её]ду)',
    re.I)
_CONDUCTOR_MARK_TEXT = re.compile(
    r'СИП-?[1234][Аа]?\s+\d+\s*[хx×]\s*\d+(?:[.,]\d+)?'
    r'(?:\s*\+\s*\d+\s*[хx×]\s*\d+(?:[.,]\d+)?)*', re.I)
_COMPONENT = r'[а-яёa-z]+[- ]?\d+(?:[-.,]\d+)*'
_POST_DESCRIPTION = re.compile(
    r'(?P<kind>(?:(?:угловая|анкерная|промежуточная|концевая) )*)'
    r'(?P<number>одно|двух|тр[её]х|четыр[её]х)стоечная(?: опора)?'
    r'(?: \((?:один (?:укос )?(?:анкерный|спаренный))(?:, один (?:укос )?(?:анкерный|спаренный))*\))?'
    rf'(?: на базе (?:стоек|стойки) (?P<posts>{_COMPONENT}(?:, стойки {_COMPONENT})*)'
    rf'(?:,? с применением (?:одной )?траверсы {_COMPONENT}(?: и оголовка {_COMPONENT})?)?)?\.?', re.I)

# Native ВОР tables are read as rows, never as one continuous raw quotation.
# A row is accepted only when the title/header/geometry and the four explicit
# cells (position, name, unit, quantity) agree; totals, materials and composite
# units are outside this bounded contract.
_VOR_TITLE = re.compile(
    r'^(?:\d+\s*)?ведомость\s+объ[её]мов\s+работ'
    r'(?:\s*\((?:начало|продолжение|окончание)\))?$', re.I)
_VOR_HEADER = ('№', 'п/п', 'наименование', 'ед', 'изм', 'количество', 'примечания')
_VOR_SECTION = re.compile(
    r'^(?P<kind>(?:строительн\w*|монтажн\w*|пусконаладочн\w*|ремонтн\w*|'
    r'строительно-монтажн\w*))\s+работы(?:\s+(?P<object>.+))?$', re.I)
# A one-line sub-scope heading such as «Земляные работы» or a standalone
# «Монтаж».  It replaces the previous section; it must not inherit it.
_SCOPE_HEADING = re.compile(
    r'(?:[А-ЯЁ][А-ЯЁа-яё-]*(?:\s+[А-ЯЁа-яё-]+)*\s+работы\s*[:.]?'
    r'|(?i:монтаж|демонтаж|строительство|реконструкция|ремонт)\s*[:.]?)')
_VOR_UNITS = {'шт': 'шт', 'м': 'м', 'км': 'км', 'компл': 'компл', 'комп': 'компл',
              'ед': 'ед', 'м2': 'м2', 'м3': 'м3', 'куб.м': 'м3', 'т': 'т',
              'кг': 'кг', 'упак': 'упак',
              # Commissioning rows use literal estimate units; keep them as read.
              'изм': 'изм', 'исп': 'исп', '100точек': '100 точек', '1линия': '1 линия'}

# Scanned ВОР rows need a few OCR spellings of the same units.  These are
# accepted only through the scan confidence gate below, never for native rows.
_SCAN_UNITS = {
    'шт': 'шт', 'wm': 'шт', 'um': 'шт', 'ит': 'шт', 'on': 'шт',
    'м': 'м', 'm': 'м', 'км': 'км', 'km': 'км', 'м2': 'м2', 'm2': 'м2',
    'м3': 'м3', 'm3': 'м3', 'компл': 'компл', 'комп': 'компл', 'т': 'т',
    'кг': 'кг', 'изм': 'изм', 'u3m': 'изм', 'измерение': 'изм',
    'измерений': 'изм', '100измерений': '100 измерений',
    '100точек': '100 точек', '1линия': '1 линия',
}
_SCAN_UNIT_ALIASES = {'wm', 'um', 'ит', 'on', 'u3m', 'измерение', 'измерений'}
_SCAN_NAME_CONFIDENCE = 0.60
_SCAN_CELL_CONFIDENCE = 0.60
_SCAN_ALIAS_CONFIDENCE = 0.60
_SCAN_POSITION_CONFIDENCE = 0.60

_OPERATION = re.compile(
    r'^(?:монтаж|установк|присоедин|подключен|прокладк|разводк|спуск|'
    r'затягиван|изоляц|'
    r'замер|повторное\s+заземлен|заземлен|'
    r'подвес|измерен|испытан|проверк|гробарк|пробарк|покраск|вывоз|заделк)\w*', re.I)


def releasable_operation(name):
    """A row name that states its own operation, not equipment or prose."""
    return bool(_OPERATION.match(name or '')) and not re.search(r'\ufffd', name or '')


_COMMISSIONING = re.compile(r'пуско[\s-]*наладочн', re.I)


def commissioning_section(section):
    """True for a commissioning section, including OCR spellings of it."""
    folded = re.sub(r'\s+', ' ', (section or '')).casefold().replace('ё', 'е')
    return bool(_COMMISSIONING.search(folded))


def releasable_row(section, name):
    """A row may stand as work: a stated operation, or an equipment item
    listed inside a commissioning section.  Construction equipment rows still
    stay review-only."""
    if releasable_operation(name):
        return True
    return (commissioning_section(section)
            and bool((name or '').strip())
            and not _vor_total(name)
            and not _vor_nonwork(section, name))


def _explicit_support_attributes(match):
    attributes = {}
    kind = match['kind'].strip()
    if kind and ' ' not in kind:
        attributes['support.kind'] = kind
        if kind.casefold()=='анкерная':  # modifies the support, not a brace
            attributes['support.anchor_required'] = 'Да'
    mark = match['posts'] or ''
    if re.fullmatch(r'СВЗ?[- ]?\d+(?:[-.,]\d+)+', mark, re.I):
        attributes['support.pole_mark'] = mark  # preserve the actual designation
    return attributes


@dataclass(frozen=True)
class _Block:
    ref: str
    raw: str
    box: tuple
    indexed: bool

    @property
    def text(self):
        return ' '.join(self.raw.split())

    @property
    def lines(self):
        return [line.strip() for line in self.raw.splitlines() if line.strip()]

    @property
    def height(self):
        return (self.box[3] - self.box[1]) / max(len(self.lines), 1)

    @property
    def y(self):
        return (self.box[1] + self.box[3]) / 2


def _blocks(page, method, index):
    box_key = 'bbox_pt' if method == 'native_text' else 'bbox_px'
    blocks = []
    for i, block in enumerate((page.get(method) or {}).get('blocks', ())):
        box = block.get(box_key)
        if not box or len(box) != 4 or box[0] >= box[2] or box[1] >= box[3]:
            continue
        ref = f'p{page["page"]}:{method}:{i}'
        record = index.get(ref) or {}
        raw = block['text']
        blocks.append(_Block(ref, raw, tuple(box), record.get('text') == raw
                             and record.get('page') == page['page'] and record.get('method') == method))
    return sorted(blocks, key=lambda b: (b.box[1], b.box[0], b.ref))


def _amount(token, integer=False):
    token = re.sub(r'\s+', '', token)
    if not re.fullmatch(r'[0-9]+' if integer else _NUM, token):
        return None
    number = Decimal(token.replace(',', '.'))
    if not number.is_finite() or number <= 0:
        return None
    if number == number.to_integral_value():
        return int(number)
    value = float(number)
    return value if math.isfinite(value) and value > 0 else None


def _site(label, anchor, sheet=None):
    return label, f'local:{anchor}', sheet


def _voltage(token):
    return re.sub(r'\s+', '', token).replace('.', ',')


def _district(token):
    token = token.strip().casefold()
    if token.isdigit():
        value = int(token)
        return value if 1 <= value <= 4 else None
    return _ROMAN_DISTRICT.get(token)


def _canonical_mark(text):
    value = str(text or '').casefold().replace('ё', 'е')
    # The damaged glyph is multiplication only between two digits. A glyph
    # anywhere else is not repaired and cannot create a match.
    value = re.sub(r'(?<=\d)\s*[ģ»]\s*(?=\d)', '×', value)
    value = re.sub(r'\s*[хx×]\s*', '×', value)
    value = re.sub(r'\s*\+\s*', '+', value)
    value = re.sub(r'(?<=\d)[.,](?=\d)', ',', value)
    value = re.sub(r'\s+', ' ', value)
    return value.replace('мм2', '').replace('мм²', '').strip(' ;,.')


def _sheet(voltage, kind='ВЛ'):
    return {'0,4': f'{kind}-0,4кВ', '6': f'{kind}-6-10кВ', '10': f'{kind}-6-10кВ'}.get(voltage)


def _route_key(text):
    text = re.sub(rf'^(?:одноцепные|двухцепные)\s+', '', text, flags=re.I)
    line = re.match(_LINE, text, re.I)
    if not line:
        return None
    # No substring match: the full remainder (feeder, supply, endpoint if any)
    # must match, with only designation punctuation/spacing normalized.
    tail = text[line.end():].strip()
    if not (re.search(r'(?<![\w])(?:[лф]\.?|линия|фидер)\s*№?\s*\d', tail, re.I)
            and re.search(r'\b(?:[КС]?ТП|ПС)\s*[-№]?\s*\w', tail, re.I)):
        return None
    return (line['kind'][:2].upper(), _voltage(line['voltage']),
            tuple(re.findall(r'[\w]+(?:[/][0-9]+)?', tail.casefold())))


def _route(label, routes):
    key = _route_key(label)
    if key is None:
        return None
    matches = {(r['name'], r['id'], r.get('sheet')) for r in routes if _route_key(r['name']) == key}
    return next(iter(matches)) if len(matches) == 1 else None


def _fact(owner, field, role, value, unit, blocks, *, raw=None, condition=None, withheld_reason=None):
    if value is None or not all(b.indexed for b in blocks):
        return None
    label, owner_id, sheet = owner
    row = dict(owner=label, owner_id=owner_id, sheet=sheet, field=field, role=role,
               value=value, unit=unit, raw=raw if raw is not None else '\n'.join(b.raw for b in blocks),
               refs=list(dict.fromkeys(b.ref for b in blocks)))
    if condition:
        row['condition'] = condition
    if withheld_reason:
        row['withheld_reason'] = withheld_reason
    return row


def _station(kind, number):
    return _site(f'{kind} №{number}', f'station:{kind}:{number}')


def _stations(blocks):
    for block in blocks:
        for i, line in enumerate(block.lines):
            start = _STATION_START.match(line)
            if not start:
                continue
            tail = line[start.end():]
            if not tail.strip() or re.match(r'^\s*[-–—№]\s*' + _STATION_NUMBER + r'\s*$', tail):
                if i + 1 < len(block.lines) and re.match(r'^\s*\d.*?\s*кВ', block.lines[i + 1], re.I):
                    tail += '\n' + block.lines[i + 1]
            if _STATION_STOP.search(tail) or re.search(rf'\b{_STATION}\b', tail, re.I):
                continue
            prefix = re.match(rf'\s*(?:[-–—]|№)\s*({_STATION_NUMBER})(?![\w/])', tail)
            ratio = re.search(rf'({_NUM})\s*/\s*({_NUM})\s*кВ\b', tail, re.I)
            power = re.search(rf'({_NUM})\s*кВА\b', tail, re.I)
            suffix = re.match(rf'\s*№\s*({_STATION_NUMBER})(?![\w/])', tail[power.end():]) if power else None
            if prefix and suffix and prefix[1] != suffix[1]:
                continue
            number = prefix or suffix
            if not number and not (power or ratio):
                continue
            kind = start['kind'].upper()
            owner = _station(kind, number[1]) if number else _site(kind, f'station:{block.ref}:{i}')
            mnemonic = re.search(r'\bмнемокод\s*[:№]?\s*(\d+)\b', tail, re.I)
            yield kind, owner, block, [
                _fact(owner, 'Номер подстанции', 'station.number', number[1], None, [block], raw=number[0]) if number else None,
                _fact(owner, 'Номинальное напряжение ВН/НН', 'station.voltage_ratio',
                      '/'.join(map(_voltage, ratio.groups())), 'кВ', [block], raw=ratio[0]) if ratio else None,
                _fact(owner, 'Мощность подстанции', 'station.power_kva', _amount(power[1]), 'кВА', [block], raw=power[0]) if power else None,
                _fact(owner, 'Мнемокод', 'station.mnemonic', mnemonic[1], None, [block], raw=mnemonic[0]) if mnemonic else None,
            ]


def _tep_order(text):
    header = _TEP_HEADER.fullmatch(text)
    if header:
        for first, second, unit_first in ((_UNIT_HEADER, _QTY_HEADER, True), (_QTY_HEADER, _UNIT_HEADER, False)):
            if re.fullmatch(rf'{first}\s+{second}(?:\s+примечание)?', header['columns'], re.I):
                return unit_first
    return None


def _tables(blocks):
    """Pair a title with a unique nearby, horizontally coincident header."""
    for title in blocks:
        tep = bool(_TITLE_TEP.fullmatch(title.text))
        if not tep and not _TITLE_LEDGER.fullmatch(title.text):
            continue
        headers = [b for b in blocks if 0 <= b.box[1] - title.box[3] <= 4 * title.height
                   and b.box[0] <= (title.box[0] + title.box[2]) / 2 <= b.box[2]
                   and (_tep_order(b.text) is not None if tep else _LEDGER_HEADER.fullmatch(b.text))]
        if len(headers) != 1:
            continue
        header, = headers
        h = header.height
        body = [b for b in blocks if b.box[1] >= header.box[3] - h / 8
                and b.box[0] >= header.box[0] - (4 if tep else 7) * h and b.box[2] <= header.box[2] + h]
        yield tep, title, header, body


def _tep_cells(block, unit_first):
    lines = block.lines
    if len(lines) < 3 or not _POS.fullmatch(lines[0]):
        return None
    for i in range(2, len(lines)):
        if not _UNIT.fullmatch(lines[i]):
            continue
        qty = i + (1 if unit_first else -1)
        name_end = min(i, qty)
        if name_end > 1 and qty < len(lines) and re.fullmatch(_NUM, lines[qty]):
            trailing = lines[max(i, qty) + 1:]
            # Refuse blocks containing more than one apparent value cell.
            if trailing and any(re.fullmatch(_NUM, line) for line in trailing):
                return None
            return (' '.join(lines[1:name_end]), lines[qty], lines[i].casefold().rstrip('.'),
                    ' '.join(trailing) or None)
    if len(lines) == 3 and re.fullmatch(r'[IVX]+', lines[2]):
        return lines[1], lines[2], None, None
    return None


def _tep_facts(title, header, body, routes, stations):
    base = [title, header]
    unit_first = _tep_order(header.text)
    project = _site('Технико-экономические показатели', title.ref)
    active = None
    prior = header
    previous_position = None
    for row in body:
        if (not row.lines or not _POS.fullmatch(row.lines[0])
                or row.box[1] - prior.box[3] > 4 * max(header.height, row.height)):
            break
        position = int(row.lines[0].rstrip('.)'))
        if previous_position is not None and position != previous_position + 1:
            break
        previous_position, prior = position, row
        cells = _tep_cells(row, unit_first)
        if not cells:
            active = None
            continue
        name, token, unit, note = cells
        blocks = [*base, row]
        value = _amount(token, unit == 'шт')
        station = re.fullmatch(rf'мощность\s+({_STATION})(?:\s*[-№]\s*({_STATION_NUMBER}))?', name, re.I)
        construction = _LENGTH.fullmatch(name)
        support = _SUPPORT.fullmatch(name)
        conductor = _CONDUCTOR.fullmatch(name)
        if station and unit == 'ква':
            active = None
            kind = station[1].upper()
            owner = _station(kind, station[2]) if station[2] else _site(kind, f'{title.ref}:station:{kind}')
            if not station[2]:
                context = [(o, b) for k, o, b, _ in stations if k == kind and b.box[3] <= title.box[1]
                           and b.box[0] < header.box[2] and b.box[2] > header.box[0]]
                if len({o for o, _ in context}) == 1:
                    owner, source = context[-1]
                    blocks = [*base, source, row]
            yield _fact(owner, 'Мощность подстанции', 'station.power_kva', value, 'кВА', blocks, raw=row.raw, condition=note)
        elif construction and unit in {'м', 'км'}:
            voltage = _voltage(construction['voltage'])
            label = construction['label']
            kind = construction['kind'][:2].upper()
            owner = _route(label, routes) or _site(label, f'{title.ref}:line:{label.casefold()}', _sheet(voltage, kind))
            active = (label, voltage, row)
            yield _fact(owner, 'Строительная длина', 'length.construction_m', _metres(token, unit), 'м', blocks, raw=row.raw, condition=note)
        elif support and unit == 'шт':
            voltage_token = re.search(rf'{_NUM}(?=\s*кВ\b)', support['label'], re.I)
            assert voltage_token is not None  # the support grammar requires it
            voltage = _voltage(voltage_token[0])
            construction_type = support['type'].casefold().replace('ё', 'е')
            route = _route(support['label'], routes)
            scope = route[1] if route else f'{title.ref}:support:{support["label"].casefold()}'
            owner = _site(name, f'{scope}:{construction_type}', route[2] if route else _sheet(voltage))
            if active:
                group_label, group_voltage, _ = active
                named = _route_key(support['label'])
                # A same-voltage row naming another feeder is a scope break.
                if voltage != group_voltage or (named and named != _route_key(group_label)):
                    active = None
            yield _fact(owner, 'Количество опор по конструкции', 'support.count', value, 'шт', blocks, raw=row.raw, condition=note)
        elif conductor and unit in {'м', 'км'}:
            # The contiguous TEP group gives a measurement scope, not proof
            # that an aggregate conductor row belongs to an external circuit.
            owner = project
            if active:
                label, voltage, group_row = active
                owner = _site(label, f'{title.ref}:conductor:{group_row.ref}', _sheet(voltage))
                blocks = [*base, group_row, row]
            condition = '; '.join(filter(None, (conductor['condition'], note))) or None
            yield _fact(owner, 'Длина провода по ТЭП', 'conductor.length_m', _metres(token, unit), 'м', blocks, raw=row.raw, condition=condition)
            mark = conductor['mark']
            withheld = ('В текстовом слое повреждён символ марки; требуется сверка PDF.'
                        if _BAD_CONDUCTOR_GLYPH.search(mark) else None)
            yield _fact(owner,'Марка провода по ТЭП','conductor.mark',mark,None,blocks,
                        raw=row.raw,condition=condition,withheld_reason=withheld)
        else:
            active = None
            fields = {'заявленная мощность': ('Заявленная мощность', 'project.requested_power_kw', 'квт', 'кВт'),
                      'уровень напряжения': ('Уровень напряжения', 'project.connection_voltage_kv', 'кв', 'кВ'),
                      'категория надежности': ('Категория надёжности', 'project.reliability_category', None, None)}
            spec = fields.get(name.casefold().replace('ё', 'е'))
            if spec and unit == spec[2]:
                field, role, _, display_unit = spec
                yield _fact(project, field, role, token if unit is None else value, display_unit, blocks, raw=row.raw, condition=note)


def _metres(token, unit):
    amount = _amount(token)
    if amount is None or unit == 'м':
        return amount
    return _amount(format(Decimal(re.sub(r'\s+', '', token).replace(',', '.')).scaleb(3), 'f'))


def _ledger_facts(title, header, body, routes):
    h = header.height
    # Require an explicit inventory group immediately below this header and
    # follow the table only to its own footer (never to the next schedule).
    if not body:
        return
    group = body[0]
    line = re.fullmatch(rf'(?:(?:одноцепные|двухцепные)\s+)?{_LINE}(?:\s+.*)?', group.text, re.I)
    if not line or group.box[1] - header.box[3] > 4 * h:
        return
    route = _route(group.text, routes)
    owner = _site(group.text, f'{title.ref}:ledger', route[2] if route else _sheet(_voltage(line['voltage'])))
    base = [title, header, group]
    footer = None
    content = []
    for b in body[1:]:
        if re.match(r'^(?:сводная\s+)?ведомость\b', b.text, re.I):
            break
        total = _LEDGER_TOTAL.fullmatch(b.text)
        if total:
            footer = b, total[1]
            break
        content.append(b)
    if not footer:
        return
    end, total = footer
    anchors = [b for b in content if len(b.lines) >= 2 and _LIST.fullmatch(b.lines[0]) and _MARK.fullmatch(b.lines[1])
               and b.box[0] < group.box[0] and b.box[2] < header.box[2] - 3 * h]
    assigned = {}
    rows = []
    for anchor in anchors:
        numbers = [int(n) for n in anchor.lines[0].split(',')]
        mark = anchor.lines[1]
        if 0 in numbers or len(set(numbers)) != len(numbers):
            continue
        for number in numbers:
            assigned.setdefault(number, set()).add(anchor.ref)
        # Require overlap with exactly one anchor and a separate right-hand
        # description column. The count must end at the header's count edge.
        right = [b for b in content if b.box[0] >= anchor.box[2] and anchor.box[1] < b.y < anchor.box[3]
                 and sum(a.box[1] < b.y < a.box[3] for a in anchors) == 1]
        descriptions = [b for b in right if re.search(r'[А-ЯЁа-яё]', b.text)]
        if len(descriptions) != 1:
            continue
        description, = descriptions
        candidates = [b for b in right if abs(b.box[2] - header.box[2]) <= 2 * h
                      and re.fullmatch(r'\d+', b.lines[-1])
                      and (b is description or b.box[0] >= description.box[2])]
        if len(candidates) != 1:
            continue
        count, = candidates
        quantity = _amount(count.lines[-1], integer=True)
        if quantity != len(numbers):
            continue
        reading = [anchor, description] + ([count] if count is not description else [])
        rows.append((numbers, mark, quantity, reading))
    unique_total = not any(len(refs) > 1 for refs in assigned.values()) and len(assigned) == int(total)
    if unique_total:
        yield _fact(owner, 'Всего опор по ведомости', 'support.total_count', _amount(total, True), 'шт', [*base, end], raw=end.raw)
    # A row's object quantity checks its enumeration, not its number of posts.
    # For this additional property require the parsed rows to reconcile to the footer.
    complete = (unique_total and len(rows) == len(anchors) and sum(r[2] for r in rows) == int(total)
                and end.indexed and all(b.indexed for b in content))
    for numbers, mark, quantity, reading in rows:
        if any(len(assigned[n]) > 1 for n in numbers):
            continue
        anchor = reading[0]
        angle = _ANGLE_SUFFIX.search(mark)
        base_mark = mark[:angle.start()] if angle else mark
        variant = _site(f'{group.text} — {base_mark} (опоры {anchor.lines[0]})', f'{anchor.ref}:support', owner[2])
        refs = [*base, *reading]
        raw = '\n'.join(b.raw for b in reading)
        yield _fact(variant, 'Марка опоры', 'support.mark', base_mark, None, refs, raw=raw)
        yield _fact(variant, 'Количество опор по марке', 'support.count', quantity, 'шт', refs, raw=raw)
        if complete:
            description = reading[1].lines
            if len(reading) == 2:  # final line of composite description is its quantity cell
                description = description[:-1]
            match = _POST_DESCRIPTION.fullmatch(' '.join(description))
            if match:
                fact = _fact(variant, 'Количество стоек на одну опору', 'support.pole_count',
                             _POST_PREFIXES[match['number'].casefold().replace('ё','е')], 'шт', [*refs, end], raw=raw,
                             condition='На каждую указанную опору по этой ведомости; не итог по строке.')
                if fact:
                    yield dict(fact, support_numbers=numbers, support_attributes=_explicit_support_attributes(match))
        if angle:
            withheld = ('Ведомость указывает один угол для группы; угол каждой опоры по этой строке не установлен.'
                        if len(numbers)>1 else None)
            yield _fact(variant, 'Угол по ведомости', 'support.angle_deg', int(angle[1]), '°', refs,
                        raw=raw, withheld_reason=withheld)


def _vor_slug(text):
    return re.sub(r'[^0-9a-zа-яё]+', '-', text.casefold().replace('ё', 'е')).strip('-')


def _vor_header_lines(block):
    return tuple(re.sub(r'\s+', ' ', line).strip().casefold().rstrip('.') for line in block.lines)


def _vor_loose_header(block):
    """A ВОР header written with other column words («вида работ», «Кол.»)."""
    joined = ' '.join(_vor_header_lines(block))
    if 'характеристик' in joined:
        return False
    return ('наименован' in joined and 'кол' in joined
            and ('ед' in joined or 'изм' in joined)
            and ('№' in joined or 'п/п' in joined))


def _vor_unit(text):
    token = re.sub(r'\s+', '', text).casefold().replace('²', '2').replace('³', '3').rstrip('.')
    return _VOR_UNITS.get(token)


def _vor_name(text):
    name = re.sub(r'^[-–—]\s*', '', text.strip())
    name = re.sub(r'\s+', ' ', name).strip()
    return name.rstrip(':').strip()


def _vor_total(name):
    folded = name.casefold().replace('ё', 'е')
    return bool(re.search(r'\b(?:всего|итого|из\s+них|в\s+том\s+числе)\b', folded))


def _vor_nonwork(section, name):
    folded_section = (section or '').casefold().replace('ё', 'е')
    folded_name = name.casefold().replace('ё', 'е')
    return bool(re.search(r'\b(?:материал|оборудован)\w*', folded_section)
                or re.match(r'^(?:материал|оборудован)\w*', folded_name))


def _vor_scope_heading(text):
    """True for a one-line work sub-scope heading, not a data row."""
    return bool(_SCOPE_HEADING.fullmatch(re.sub(r'\s+', ' ', text or '').strip()))


def _vor_row(block, section):
    lines = block.lines
    if len(lines) != 4:
        return None
    if not re.fullmatch(r'\d+[.)]?', lines[0].strip()):
        return None
    unit = _vor_unit(lines[2])
    if not unit:
        return None
    amount = _amount(lines[3].strip(), integer=(unit == 'шт'))
    if amount is None:
        return None
    name = _vor_name(lines[1])
    if not name or _vor_total(name) or _vor_nonwork(section, name):
        return None
    return int(lines[0].strip().rstrip('.)')), name, amount, unit


def _vor_tables(blocks):
    headers = []
    for block in blocks:
        tokens = _vor_header_lines(block)
        if tokens == _VOR_HEADER:
            headers.append((block, True))
        elif _vor_loose_header(block):
            headers.append((block, False))
    for header, exact in headers:
        if exact:
            titles = [b for b in blocks if b.box[3] <= header.box[1]
                      and header.box[1] - b.box[3] <= 6 * header.height
                      and b.box[0] <= (header.box[0] + header.box[2]) / 2 <= b.box[2]
                      and _VOR_TITLE.fullmatch(b.text)]
        else:
            # A right-aligned title still owns the grid; require any overlap
            # with the header instead of its exact centre.
            titles = [b for b in blocks if b.box[3] <= header.box[1]
                      and header.box[1] - b.box[3] <= 6 * header.height
                      and min(b.box[2], header.box[2]) - max(b.box[0], header.box[0]) > 0
                      and _VOR_TITLE.fullmatch(b.text)]
        if len(titles) != 1:
            continue
        title = titles[0]
        later = [h.box[1] for h, _ in headers if h.box[1] > header.box[1] + 1]
        bottom = min(later) if later else float('inf')
        body = [b for b in blocks if b.box[1] >= header.box[3] - header.height / 8
                and b.box[1] < bottom
                and b.box[0] >= header.box[0] - 2 * header.height
                and b.box[2] <= header.box[2] + 2 * header.height]
        yield title, header, body


def _vor_continuation(row_block, candidate, previous):
    """A one-line caption continuation directly below the row's name cell."""
    if len(candidate.lines) != 1 or _vor_total(candidate.text):
        return False
    if _VOR_SECTION.fullmatch(candidate.text) or _vor_scope_heading(candidate.text):
        return False
    gap = candidate.box[1] - previous.box[3]
    row_height = max(1.0, row_block.box[3] - row_block.box[1])
    if gap < -2 or gap > 2 * row_height:
        return False
    return (candidate.box[0] >= row_block.box[0] - 2
            and candidate.box[2] <= row_block.box[2] + 2)


def _vor_continuation_used(text, entries):
    """True when the same caption fragment already sits in an earlier row.

    Some sheets repeat a wrapped caption as a separate overlay block.  The
    overlay must not be glued to the next row, whose own caption is complete.
    """
    folded = re.sub(r'\s+', ' ', text or '').strip().casefold()
    return bool(folded) and any(folded in entry[1].casefold() for entry in entries)


def _vor_facts(blocks, index):
    """Return one typed fact per proven native ВОР row.

    The table region is bounded by its own title/header and the next header.
    A row must have exactly four lines: position, name, simple unit, quantity.
    Totals, material/equipment sections and composite units are intentionally
    outside this contract.  Identical repeated rows merge citations; conflicting
    readings stay visible but withhold the numeric value.
    """
    for title, header, body in _vor_tables(blocks):
        ordered = sorted(body, key=lambda b: (b.box[1], b.box[0], b.ref))
        has_section = any(_VOR_SECTION.fullmatch(b.text) for b in ordered)
        scope_from_leading = False
        if has_section:
            section = None
            section_block = None
            section_from_title = False
        else:
            # Without a recognized section line the table has no reliable
            # material boundary, so any material/equipment heading keeps it
            # outside the contract.
            header_like = [b for b in ordered
                           if not re.fullmatch(r'\d+[.)]?', b.lines[0].strip())]
            if any(_vor_nonwork(b.text, '') for b in header_like):
                continue
            # A continuation sheet of the same form has no repeated section
            # line.  A table that opens directly with a data row uses its own
            # title; a lone one-line scope header ("Монтаж СТП 10/0.4кВ") is
            # used instead.  Any other leading block keeps the table outside
            # the contract.
            first = next((i for i, b in enumerate(ordered)
                          if _vor_row(b, title.text) is not None), None)
            leading = ordered[:first] if first is not None else ordered
            if first is None:
                continue
            if leading:
                if (len(leading) != 1 or len(leading[0].lines) != 1
                        or _vor_total(leading[0].text)):
                    continue
                section = leading[0].text
                section_block = leading[0]
                section_from_title = False
                scope_from_leading = True
            else:
                section = title.text
                section_block = title
                section_from_title = True
        entries = []
        consumed: set[int] = set()
        for i, block in enumerate(ordered):
            if i in consumed:
                continue
            if _VOR_SECTION.fullmatch(block.text):
                section = block.text
                section_block = block
                section_from_title = False
                scope_from_leading = False
                continue
            if _vor_scope_heading(block.text):
                # A sub-scope such as «Земляные работы» replaces the previous
                # section instead of silently inheriting it.
                section = block.text
                section_block = block
                section_from_title = False
                scope_from_leading = False
                continue
            row = _vor_row(block, section)
            if row is None:
                continue
            if not (title.indexed and header.indexed and section_block is not None
                    and section_block.indexed and block.indexed):
                continue
            position, name, value, unit = row
            reading = [block]
            previous = block
            for j in range(i + 1, len(ordered)):
                candidate = ordered[j]
                if not _vor_continuation(block, candidate, previous):
                    break
                if _vor_continuation_used(candidate.text, entries):
                    consumed.add(j)
                    break
                reading.append(candidate)
                consumed.add(j)
                previous = candidate
            if len(reading) > 1:
                name = re.sub(r'\s+', ' ', ' '.join(
                    [name, *(b.text for b in reading[1:])])).strip()
            entries.append((position, name, value, unit, reading, section,
                            section_block, section_from_title, scope_from_leading))
        groups = {}
        for entry in entries:
            key = (re.sub(r'\s+', ' ', entry[5]).strip().casefold(), entry[0],
                   re.sub(r'\s+', ' ', entry[1]).strip().casefold())
            groups.setdefault(key, []).append(entry)
        for rows in groups.values():
            position, name = rows[0][0], rows[0][1]
            section = rows[0][5]
            section_block = rows[0][6]
            from_title = rows[0][7]
            from_leading = rows[0][8]
            distinct = {(row[2], row[3]) for row in rows}
            refs = [title.ref, header.ref, section_block.ref]
            refs.extend(b.ref for row in rows for b in row[4])
            refs = list(dict.fromkeys(refs))
            if not all(ref in index for ref in refs):
                continue
            label = (f'{section} — поз. {position}' if (from_title or from_leading) else
                     f'Ведомость объёмов работ — {section} — поз. {position}')
            owner_id = f'local:vor:{header.ref}:{_vor_slug(section)}:{position}:{_vor_slug(name)}'
            proof = {'title_ref': title.ref, 'header_ref': header.ref, 'section_ref': section_block.ref,
                     'section_from_title': from_title, 'scope_from_leading': from_leading,
                     'row_refs': [b.ref for row in rows for b in row[4]],
                     'columns': ['position', 'name', 'unit', 'quantity'],
                     'title': title.text, 'section': section, 'position': position, 'name': name,
                     'header_box': list(header.box), 'row_box': list(rows[0][4][0].box)}
            condition = 'Строка ведомости объёмов работ; не итог и не материал/оборудование.'
            if commissioning_section(section) and not releasable_operation(name):
                condition = ('Строка пусконаладочного раздела; названо оборудование, '
                             'не операция. Не итог и не материал.')
            if from_title:
                condition += ' Раздел в таблице не указан; принадлежность определена заголовком ведомости.'
            elif from_leading:
                condition += ' Раздел в таблице не указан; принадлежность определена строкой-заголовком.'
            raw = '\n\n'.join(b.raw for row in rows for b in row[4])
            if len(distinct) > 1:
                yield {'owner': label, 'owner_id': owner_id, 'sheet': None, 'field': name,
                       'role': 'work.table_quantity', 'value': None, 'unit': rows[0][3],
                       'raw': raw, 'refs': refs,
                       'withheld_reason': 'Конфликт чтений строки ведомости; значение не выбрано.',
                       'conflict_values': [{'value': value, 'unit': unit}
                                           for value, unit in sorted(distinct)],
                       'proof': proof}
            else:
                value, unit = next(iter(distinct))
                yield {'owner': label, 'owner_id': owner_id, 'sheet': None, 'field': name,
                       'role': 'work.table_quantity', 'value': value, 'unit': unit,
                       'raw': raw, 'refs': refs,
                       'condition': condition,
                       'proof': proof}


# Scanned ВОР sheets keep the same bounded contract, but OCR needs a few
# spellings of the same words.  These patterns are used only for raster forms
# and only together with the cell confidence gates below.
_SCAN_VOR_TITLE = re.compile(
    r'ведомост\w*.*(?:объ[её]м|одъем|обьем|odbemo).*ра(?:бот|дот)'
    r'|ведомост\w*.*пуско[\s-]*наладочн\w*.*ра(?:бот|дот)',
    re.I)
_SCAN_VOR_SECTION = re.compile(
    r'^(?:[a-zа-я]*)?(?:строительно[\s-]*монтажн\w*|строительн\w*|'
    r'монтажн\w*|пуско[\s-]*наладочн\w*|ремонтн\w*)\s+ра(?:бот|дот)\w*'
    r'(?:\s+.*)?$', re.I)
_SCAN_SECTION_CONFIDENCE = 0.45
_SCAN_TITLE_CONFIDENCE = 0.45
_SCAN_CONTINUATION_CONFIDENCE = 0.60
_SCAN_TRAILING_WORD = re.compile(
    r'(?:^|\s)(?:и|в|во|на|по|с|со|для|из|от|до|к|ко|о|об|при|или|а|но)\s*$',
    re.I)


def _scan_text(text):
    return re.sub(r'\s+', ' ', (text or '')).strip()


def _scan_unit(text):
    token = re.sub(r'\s+', '', text or '').casefold()
    token = token.replace('²', '2').replace('³', '3').rstrip('.')
    return _SCAN_UNITS.get(token)


def _scan_section(text):
    folded = _scan_text(text).casefold().replace('ё', 'е')
    folded = re.sub(r'^[^0-9a-zа-я]+', '', folded)
    return bool(_SCAN_VOR_SECTION.fullmatch(folded))


def _scan_vor_title(text):
    folded = _scan_text(text).casefold().replace('ё', 'е')
    return bool(_SCAN_VOR_TITLE.search(folded))


def _scan_incomplete_name(name):
    """A caption clipped by OCR is not published as if it were complete."""
    text = _scan_text(name)
    if not text:
        return True
    if text.count('(') > text.count(')') or text.count('[') > text.count(']'):
        return True
    return bool(_SCAN_TRAILING_WORD.search(text))


def _scan_columns(form):
    """Return the four ВОР columns, inferring clipped unit/position headers."""
    name = (form.columns or {}).get('name')
    qty = (form.columns or {}).get('qty')
    if name is None or qty is None or qty <= name:
        return None
    unit = (form.columns or {}).get('unit')
    if unit is None and qty > name + 1:
        unit = qty - 1
    pos = (form.columns or {}).get('pos')
    if pos is None and name > 0:
        pos = 0
    if not (pos is not None and pos < name < unit < qty):
        return None
    if not getattr(form, 'continuation', False):
        header_name = form.header[name] if name < len(form.header) else None
        header_qty = form.header[qty] if qty < len(form.header) else None
        if not header_name or not header_qty:
            return None
        if 'наимен' not in header_name['text'].casefold():
            return None
        if 'кол' not in header_qty['text'].casefold():
            return None
        for cell in (header_name, header_qty):
            conf = cell.get('conf')
            if conf is not None and conf < _SCAN_TITLE_CONFIDENCE:
                return None
    return {'pos': pos, 'name': name, 'unit': unit, 'qty': qty}


def _scan_cell(row, index):
    if index is None or index >= len(row):
        return None
    return row[index]


def _scan_cell_text(row, index):
    cell = _scan_cell(row, index)
    return _scan_text(cell['text']) if cell else ''


def _scan_row_confidence(row, columns, minima):
    for role, minimum in minima.items():
        cell = _scan_cell(row, columns[role])
        conf = cell.get('conf') if cell else None
        if conf is None or conf < minimum:
            return False
    return True


def _vor_scan_facts(document, index, forms):
    """Read ВОР rows from scanned grids, one drawn row at a time.

    A scan is admitted only when the page carries a ВОР title, the drawn grid
    declares name/quantity columns, and a recognized work section appears in
    the grid.  A row is published only with four readable cells (position,
    name, simple unit, quantity) above the confidence gates.  Group rows such
    as «Установка опор, всего» and «в том числе» stay review context: they are
    never converted into quantities of their own.
    """
    pages = {page['page']: page for page in document['pages']}
    section_by_page = {}
    for form in forms:
        if form.source != 'raster':
            continue
        # A grid explicitly read as another document form (опоры ledger, ТЭП,
        # poster list) is not a ВОР just because the page also has a ВОР title.
        if form.kind not in {'spec', 'work_scope'}:
            continue
        page = pages.get(form.page)
        if page is None:
            continue
        if (page.get('native_text') or {}).get('status') == 'usable':
            continue
        titles = [b for b in _blocks(page, 'ocr', index) if _scan_vor_title(b.text)]
        if not titles:
            continue
        title = titles[0]
        columns = _scan_columns(form)
        if columns is None:
            continue
        entries = []
        section = section_by_page.get(form.page) if form.continuation else None
        last = None
        for offset, row in enumerate(form.rows):
            row_index = offset + 1
            position_text = _scan_cell_text(row, columns['pos'])
            name_text = _scan_cell_text(row, columns['name'])
            unit_text = _scan_cell_text(row, columns['unit'])
            qty_text = _scan_cell_text(row, columns['qty'])
            name_cell = _scan_cell(row, columns['name'])
            if (_scan_section(name_text)
                    and not re.fullmatch(r'\d{1,3}[.)]?', position_text)
                    and (name_cell is None
                         or (name_cell.get('conf') or 0) >= _SCAN_SECTION_CONFIDENCE)):
                section = name_text
                last = None
                continue
            if (_vor_scope_heading(name_text)
                    and not position_text and not unit_text and not qty_text
                    and (name_cell is None
                         or (name_cell.get('conf') or 0) >= _SCAN_SECTION_CONFIDENCE)):
                # A sub-scope replaces the section; it never inherits it.
                section = _scan_text(name_text)
                last = None
                continue
            if section is None:
                continue
            # A name-only row directly below continues the caption.
            if (name_text and not position_text and not unit_text and not qty_text
                    and not _scan_section(name_text) and not _vor_total(name_text)):
                if (last is not None and offset == last['last_offset'] + 1
                        and (name_cell.get('conf') or 0) >= _SCAN_CONTINUATION_CONFIDENCE):
                    last['name'] = _scan_text(last['name'] + ' ' + name_text)
                    last['reading'].append((row_index, columns['name'], name_text))
                    last['continuations'].append(
                        (row_index, columns['name'], name_text))
                    last['last_offset'] = offset
                    continue
                last = None
                continue
            if not re.fullmatch(r'\d{1,3}[.)]?', position_text):
                last = None
                continue
            if not _scan_row_confidence(row, columns, {
                    'pos': _SCAN_POSITION_CONFIDENCE,
                    'name': _SCAN_NAME_CONFIDENCE,
                    'unit': _SCAN_CELL_CONFIDENCE,
                    'qty': _SCAN_CELL_CONFIDENCE}):
                last = None
                continue
            name = _vor_name(name_text)
            if (not name or _vor_total(name) or _vor_nonwork(section, name)
                    or not releasable_row(section, name)):
                last = None
                continue
            unit = _scan_unit(unit_text)
            if not unit:
                last = None
                continue
            token = unit_text.casefold().replace(' ', '')
            if token in _SCAN_UNIT_ALIASES:
                unit_cell = _scan_cell(row, columns['unit'])
                if (unit_cell.get('conf') or 0) < _SCAN_ALIAS_CONFIDENCE:
                    last = None
                    continue
            if re.fullmatch(r'0\d+', qty_text.replace(' ', '')):
                last = None
                continue
            value = _amount(qty_text, integer=(unit == 'шт'))
            if value is None:
                last = None
                continue
            reading = [(row_index, columns['pos'], position_text)]
            reading.append((row_index, columns['name'], name_text))
            reading.append((row_index, columns['unit'], unit_text))
            reading.append((row_index, columns['qty'], qty_text))
            last = {
                'section': section,
                'position': int(position_text.rstrip('.)')),
                'position_text': position_text,
                'name': name,
                'unit': unit,
                'unit_text': unit_text,
                'qty_text': qty_text,
                'value': value,
                'reading': reading,
                'continuations': [],
                'row_index': row_index,
                'last_offset': offset,
            }
            entries.append(last)
        if section:
            section_by_page[form.page] = section
        # A clipped caption stays in review; it is not published as a fact.
        entries = [entry for entry in entries
                   if not _scan_incomplete_name(entry['name'])]
        groups = {}
        for entry in entries:
            key = (entry['section'].casefold(), entry['position'],
                   entry['name'].casefold())
            groups.setdefault(key, []).append(entry)
        for rows in groups.values():
            first = rows[0]
            position = first['position']
            name = first['name']
            section = first['section']
            distinct = {(row['value'], row['unit']) for row in rows}
            reading = [item for row in rows for item in row['reading']]
            refs = [title.ref]
            refs.extend(form.cell_ref(row_index, column)
                        for row_index, column, _ in reading)
            refs = list(dict.fromkeys(refs))
            row_cells = [form.rows[first['row_index'] - 1][columns[role]]
                         for role in ('pos', 'name', 'unit', 'qty')]
            row_boxes = [cell['box'] for cell in row_cells if cell]
            row_box = ([min(box[0] for box in row_boxes),
                        min(box[1] for box in row_boxes),
                        max(box[2] for box in row_boxes),
                        max(box[3] for box in row_boxes)] if row_boxes else [])
            raw = '\n'.join([title.text, *(text for _, _, text in reading)])
            label = f'Ведомость объёмов работ — {section} — поз. {position}'
            owner_id = (f'local:vor-scan:{form.table_id}:{_vor_slug(section)}:'
                        f'{position}:{_vor_slug(name)}')
            proof = {
                'source': 'raster',
                'table_id': form.table_id,
                'header_ref': form.cell_ref(0, columns['name']),
                'title_ref': title.ref,
                'section': section,
                'position': position,
                'position_text': first['position_text'],
                'name': name,
                'unit_text': first['unit_text'],
                'qty_text': first['qty_text'],
                'unit': first['unit'],
                'value': first['value'],
                'row': first['row_index'],
                'row_refs': refs,
                'row_box': row_box,
                'continuations': first['continuations'],
                'columns': columns,
                'title': title.text,
            }
            condition = ('Строка ведомости объёмов работ; прочитана по ячейкам '
                         'сканированной таблицы; не итог и не материал/оборудование. '
                         'Значение принято при согласии четырёх ячеек и уверенности не ниже 0.6.')
            if commissioning_section(section) and not releasable_operation(name):
                condition = ('Строка пусконаладочного раздела; названо оборудование, '
                             'не операция. Прочитана по четырём ячейкам сканированной '
                             'таблицы при уверенности не ниже 0.6; не итог и не материал.')
            if len(distinct) > 1:
                yield {'owner': label, 'owner_id': owner_id, 'sheet': None,
                       'field': name, 'role': 'work.table_quantity',
                       'value': None, 'unit': first['unit'], 'raw': raw,
                       'refs': refs,
                       'withheld_reason': 'Конфликт чтений строки ведомости; значение не выбрано.',
                       'conflict_values': [{'value': value, 'unit': unit}
                                           for value, unit in sorted(distinct)],
                       'proof': proof}
            else:
                value, unit = next(iter(distinct))
                yield {'owner': label, 'owner_id': owner_id, 'sheet': None,
                       'field': name, 'role': 'work.table_quantity',
                       'value': value, 'unit': unit, 'raw': raw,
                       'refs': refs, 'condition': condition, 'proof': proof}


def _plate_facts(document, index, forms):
    """Return one typed fact per proven poster-request row.

    A row is published only when every drawn cell of that row is also a whole
    line of an indexed text block on the same page.  The cells themselves add
    the precise locator later through ``attach_cell_evidence``; they never
    create the fact on their own.  A scanned row below 0.6 confidence is kept
    as a refused fact, not as a number.
    """
    from .form_tables import REVIEW_CONFIDENCE, _norm, plate_rows

    def overlap(first, second):
        return (min(first[2], second[2]) > max(first[0], second[0])
                and min(first[3], second[3]) > max(first[1], second[1]))

    # A cell can only be cited if its line exists in an indexed block that also
    # covers the cell.  OCR boxes are in render pixels; cells are in PDF points.
    blocks_by_page = {}
    for page in document['pages']:
        dpi = float((page.get('render') or {}).get('dpi') or 0)
        found = []
        for method in ('native_text', 'ocr'):
            for block in _blocks(page, method, index):
                if not block.indexed:
                    continue
                box = tuple(block.box)
                if method == 'ocr':
                    if dpi <= 0:
                        continue
                    box = tuple(value * 72.0 / dpi for value in box)
                found.append((block, box, {_norm(line) for line in block.lines}))
        blocks_by_page[page['page']] = found

    for form, row_index, name, value, confidence, _ in plate_rows(forms):
        row = form.rows[row_index - 1] if row_index - 1 < len(form.rows) else []
        cells = [cell for cell in row if cell]
        if not cells:
            continue
        qty_column = form.columns.get('qty')
        blocks = []
        rejected = False
        for column, cell in enumerate(row):
            if not cell:
                continue
            found = [(block, box) for block, box, lines
                     in blocks_by_page.get(form.page, ())
                     if _norm(cell['text']) in lines and overlap(box, cell['box'])]
            if not found:
                # A vector row is exact and every cell must be in the text
                # layer.  On a scan the grid is the reader, so only the
                # quantity cell needs an independent text-layer sighting.
                if form.source == 'vector' or column == qty_column:
                    rejected = True
                    break
                continue
            for block, _ in found:
                if block not in blocks:
                    blocks.append(block)
        if rejected or not blocks:
            continue
        weak = (form.source != 'vector'
                and (confidence is None or confidence < REVIEW_CONFIDENCE))
        row_fact = {
            'owner': 'Заявка на плакаты безопасности',
            'owner_id': f'local:poster:{form.table_id}:{row_index}:{_vor_slug(name)}',
            'sheet': None,
            'field': name,
            'role': 'poster.count',
            'value': None if weak else value,
            'unit': 'шт',
            'raw': '\n'.join(cell['text'] for cell in cells),
            'refs': list(dict.fromkeys(block.ref for block in blocks)),
            'condition': (
                'Строка заявки на плакаты; прочитана по ячейкам нарисованной '
                'таблицы; количество плакатов, не опор и не аппаратов.'
                if form.source != 'vector' else
                'Строка заявки на плакаты; количество плакатов, не опор и не аппаратов.'),
            'proof': {
                'table_id': form.table_id,
                'source': form.source,
                'row': row_index,
                'caption': form.caption,
                'columns': ['name', 'qty'],
                'name': name,
                'value': value,
                'cells': [form.cell_ref(row_index, column)
                          for column, cell in enumerate(row) if cell],
            },
        }
        if weak:
            row_fact['withheld_reason'] = 'Ячейка таблицы ниже 0.6 — значение не выбрано.'
        yield row_fact


def _climate(blocks, tables):
    by_ref = {b.ref:b for b in blocks if b.indexed}
    labels = {'нормативная толщина стенки гололеда': ('Толщина стенки гололёда', 'climate.ice_thickness', 'мм'),
              'нормативная скорость ветра': ('Скорость ветра', 'climate.wind_speed', 'м/с')}
    for left in blocks:
        if not left.indexed:
            continue
        page = left.ref.split(':')[0][1:]
        owner = _site(f'Климатические условия, строка на с. {page}', 'climate:'+left.ref)
        label = left.text.casefold().replace('ё','е')
        if label in labels:
            field, role, unit = labels[label]
            matches = [(b, re.fullmatch(rf'({_NUM})\s*{unit}\.?', b.text, re.I)) for b in blocks
                       if b.indexed and b.box[0] >= left.box[2] and abs(b.y-left.y) <= left.height*.55]
            good = [(b,m) for b,m in matches if m is not None]
            if len(good) == 1:
                b,m = good[0]
                yield _fact(owner,field,role,_amount(m[1]),unit,[left,b])
        elif re.match(r'ра(?:йон|дон) климатических условий по\b', label):
            # ТЭХ may wrap its left label onto a second line. OCR corrupts the
            # first letters of «гололёду», but the whole ice/wind pair is required.
            pair = r'(?:голол[её]ду|20лоледу)\s*/\s*ветру\.?'
            if re.fullmatch(rf'ра(?:йон|дон) климатических условий по {pair}', label):
                rightmost, bottom, proof = left.box[2], left.box[3], [left]
            elif re.fullmatch(r'ра(?:йон|дон) климатических условий по', label):
                tails = [b for b in blocks if b.indexed and b.box[0] >= left.box[0]
                         and b.box[2] <= left.box[2]+left.height and 0 <= b.box[1]-left.box[3] <= left.height
                         and re.fullmatch(pair,b.text,re.I)]
                if len(tails) != 1:
                    continue
                tail = tails[0]
                rightmost, bottom, proof = max(left.box[2],tail.box[2]), tail.box[3], [left,tail]
            else:
                continue
            values = [(b,re.fullmatch(r'([1-9])\s*/\s*([1-9])',b.text)) for b in blocks
                      if b.indexed and b.box[0] > rightmost and left.box[1] <= b.y <= bottom]
            values = [(b,m) for b,m in values if m is not None]
            if len(values) == 1:
                b,m = values[0]
                proof = [*proof,b]
                scope = tables.get(frozenset(p.ref for p in proof))
                if scope and all(r in by_ref for r in scope[1]):
                    number, refs = scope
                    owner = _site(f'Таблица характеристик по заданию №{number} (с. {page})', 'climate:'+refs[-1])
                    proof = [*(by_ref[r] for r in refs),*proof]
                limit = 'Значение строки; принадлежность конкретной линии не подтверждена.'
                yield _fact(owner,'Район по гололёду','project.ice_district',int(m[1]),None,proof,condition=limit)
                yield _fact(owner,'Район по ветру','project.wind_district',int(m[2]),None,proof,condition=limit)
        else:
            # A plan note states the districts as a prose pair, not as a
            # two-column table: «II район по ветру, II по гололеду».
            pair = _DISTRICT_PAIR.search(label)
            if not pair:
                continue
            first, second = _district(pair['a']), _district(pair['b'])
            first_dir = 'wind' if pair['a_dir'].casefold().startswith('ветр') else 'ice'
            second_dir = 'wind' if pair['b_dir'].casefold().startswith('ветр') else 'ice'
            if first is None or second is None or first_dir == second_dir:
                continue
            values = {first_dir: first, second_dir: second}
            limit = 'Значение строки; принадлежность конкретной линии не подтверждена.'
            if 'ice' in values:
                yield _fact(owner, 'Район по гололёду', 'project.ice_district',
                            values['ice'], None, [left], condition=limit)
            if 'wind' in values:
                yield _fact(owner, 'Район по ветру', 'project.wind_district',
                            values['wind'], None, [left], condition=limit)


def _cabinet_facts(document, index):
    from .cabinet_schedule import scoped_cabinet_rows
    from .discovery import records_for_discovery

    records = {r['evidence_id']: r for r in records_for_discovery(document)}
    for row, volume, scope, _, narrative in scoped_cabinet_rows(records):
        source = [*row['designation_blocks'], row['body']]
        evidence = [*source, *row['geometry'], *scope, *narrative]
        blocks = []
        for item in evidence:
            ref = item['evidence_id']
            rec = index.get(ref, {})
            indexed = (rec.get('text') == item['text'] and rec.get('page') == item['page']
                       and rec.get('method') == item['source'])
            blocks.append(_Block(ref, item['text'], tuple(item['bbox_px']), indexed))
        owner = _site(f'Щит учёта — том №{volume}', f'cabinet:volume:{volume}')
        reading = '\n'.join(r['text'] for r in source)
        condition = 'По спецификации указанного тома; не привязано к отдельной опоре и не суммируется с монтажом.'
        yield _fact(owner, 'Обозначение щита учёта', 'cabinet.designation', row['designation'], None,
                    blocks, raw=reading, condition=condition)
        yield _fact(owner, 'Количество щитов по спецификации', 'cabinet.specification_count', _amount(row['qty'], True),
                    row['unit'], blocks, raw=reading, condition=condition)


def _assignment_work_kind(blocks, digest):
    """Read a numbered assignment item; its wording is not an object-view code."""
    headings = [b for b in blocks if re.fullmatch(r'задание на проектирование(?: объекта)?', b.text, re.I)]
    if len(headings) != 1:
        return
    title, = headings
    lines = [(line, b) for b in blocks if b.box[1] >= title.box[3] for line in b.lines]
    marker = re.compile(r'\d+[.)]')
    for i, (label, _) in enumerate(lines):
        if not (i and re.fullmatch(r'вид работ\s*:', label, re.I) and marker.fullmatch(lines[i-1][0])):
            continue
        # Stop only at the next numbered item, never at a PDF block break:
        # a second line can qualify or contradict the first reading.
        end = next((j for j in range(i+1, min(i+8, len(lines))) if marker.fullmatch(lines[j][0])), None)
        if end is None or end == i+1:
            continue
        raw = '\n'.join(text for text, _ in lines[i:end])
        value = ' '.join(text for text, _ in lines[i+1:end])
        simple = re.fullmatch(r'(?:новое |капитальное |новое капитальное )?строительство|реконструкция|капитальный ремонт', value, re.I)
        proof = [title, *(b for _, b in lines[i-1:end+1])]
        yield _fact(('Проект', f'project:doc:{digest}', None), 'Вид работ по заданию',
                    'project.work_kind', value, None, proof, raw=raw,
                    condition='Формулировка задания, не справочный вид объекта и не характеристика отдельной линии.',
                    withheld_reason=None if simple else 'Нет однозначного вида работ; сохранено полное чтение пункта.')


def _repair_conductor_marks(facts, index):
    """Resolve a damaged multiplication glyph only from identical clean readings.

    The published value must be letter-for-letter equal to the damaged value;
    only the multiplication glyph changes. A clean form that adds or removes a
    conductor (for example ``+1х16``) is a different reading and never authorizes
    a repair. At least two clean readings on different pages must agree.

    The damaged row stays in ``raw``; the repaired value cites both the original
    row and the clean corroborating blocks. Otherwise the fact stays withheld.
    """
    clean = {}
    for ref, rec in index.items():
        if rec.get('method') not in {'native_text', 'ocr'}:
            continue
        text = rec.get('text')
        if not isinstance(text, str) or any(ch in text for ch in ('ģ', '»')):
            continue
        for match in _CONDUCTOR_MARK_TEXT.finditer(text):
            raw = ' '.join(match.group(0).split())
            canonical = _canonical_mark(raw)
            if '×' not in canonical:
                continue
            entry = clean.setdefault(canonical, {'raw': raw, 'refs': []})
            if ref not in entry['refs']:
                entry['refs'].append(ref)
    if not clean:
        return
    for row in facts:
        if row.get('role') != 'conductor.mark' or not row.get('withheld_reason'):
            continue
        base = _canonical_mark(row.get('value'))
        if '×' not in base:
            continue
        info = clean.get(base)
        if info is None:
            continue
        if len({ref.split(':')[0] for ref in info['refs']}) < 2:
            continue
        note = ('Марка восстановлена по чистым чтениям; повреждённая строка '
                'сохранена в источнике.')
        row['value'] = info['raw']
        row['refs'] = list(dict.fromkeys([*row['refs'], *info['refs']]))
        row['condition'] = ' '.join(filter(None, (row.get('condition'), note)))
        row['raw'] = row['raw'].rstrip() + '\n\n' + info['raw']
        row.pop('withheld_reason', None)


def extract_project_facts(document, routes, index, *, climate_tables=None, forms=None) -> list[dict]:
    """Return document-local, source-cited facts from the given prepared pages.

    Native and OCR geometry are processed independently. Agreeing values merge
    citations and literal readings; differing values remain separate. Local IDs
    are scoped to this document.
    """
    facts = {}
    literals = {}
    station_mentions = []
    assignment_readings = []
    assigned_power = []
    requested_power = []

    def add(rows):
        for row in rows:
            if row is None:
                continue
            key = tuple(row.get(k) for k in ('owner_id', 'role', 'value', 'unit', 'condition', 'unassigned', 'withheld_reason'))
            literals.setdefault(key, {})[row['raw']] = None
            if key in facts:
                refs = facts[key]['refs']
                refs.extend(ref for ref in row['refs'] if ref not in refs)
            else:
                facts[key] = row

    for page in sorted(document['pages'], key=lambda p: p['page']):
        for method in ('native_text', 'ocr'):
            blocks = _blocks(page, method, index)
            if method == 'native_text' and (page.get(method) or {}).get('status') == 'usable':
                assignment_readings.extend(_assignment_work_kind(blocks, document['document']['sha256']))
                assigned_power.extend(connection_power.assignment_readings(blocks))
                add(_vor_facts(blocks, index))
            requested_power.extend(connection_power.form_readings(blocks))
            stations = list(_stations(blocks))
            station_mentions.extend(stations)
            add(_climate(blocks, climate_tables or {}))
            for tep, title, header, body in _tables(blocks):
                if tep:
                    add(_tep_facts(title, header, body, routes, stations))
                else:
                    add(_ledger_facts(title, header, body, routes))
    aliases = {}
    def mnemonic(readings):
        return next((r['value'] for r in readings if r and r['role']=='station.mnemonic'),None)
    for kind,owner,_,readings in station_mentions:
        code = mnemonic(readings)
        if code and any(r and r['role']=='station.number' for r in readings):
            aliases.setdefault((kind,code),set()).add(owner)
    for kind,owner,_,readings in station_mentions:
        if not any(r and r['role']=='station.number' for r in readings):
            matches = aliases.get((kind,mnemonic(readings)),set())
            if len(matches)==1:
                label, ident, _ = next(iter(matches))
                readings = [dict(r,owner=label,owner_id=ident) for r in readings if r]
            else:
                readings = [dict(r, owner_id=f'local:unassigned:{kind}', unassigned=True) for r in readings if r]
        add(readings)
    add(_cabinet_facts(document, index))
    if forms:
        add(_vor_scan_facts(document, index, forms))
        add(_plate_facts(document, index, forms))
    add(assignment_readings)
    # The maximum in an assignment and the explicit requested total refer to
    # the same connection only under the same literal contract identifier.
    def proven_ids(rows):
        return {key for key, token, proof, _ in rows if all(b.indexed for b in proof) and _amount(token) is not None}
    matched = proven_ids(assigned_power) & proven_ids(requested_power)
    for key, token, proof, raw in assigned_power + requested_power:
        if key in matched:
            owner = _site('Присоединение по договору ТП №'+key, 'connection:'+key)
            add([_fact(owner, 'Запрашиваемая мощность присоединения', 'connection.requested_power_kw',
                       _amount(token), 'кВт', proof, raw=raw,
                       condition='Мощность по заявке, не номинальная мощность подстанции.')])
    for key, row in facts.items():
        row['raw'] = '\n\n'.join(literals[key])
    _repair_conductor_marks(list(facts.values()), index)
    if forms:
        from .form_tables import attach_cell_evidence
        attach_cell_evidence(facts.values(), forms)
    return list(facts.values())
