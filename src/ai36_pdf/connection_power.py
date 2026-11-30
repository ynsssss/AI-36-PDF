"""Contract-scoped readings of requested active power; never an asset rating."""
import re

_ID = r'\d{4}/[А-ЯЁ]+/[А-ЯЁ]?\d+'
_NUM = r'[0-9]+(?:[.,][0-9]+)?'
_BULLET = {'§', '▪', '•'}
_ITEM = re.compile(r'\d+[.)]')
_BASIS = re.compile(rf'\bДоговор ТП №\s*({_ID}),\s*заявитель\b', re.I)
_MAX = re.compile(rf'Максимальная мощность ({_NUM}) кВт(?:, уровень напряжения {_NUM} кВ)?[;.]?', re.I)
_TOTAL = re.compile(rf'Итоговая запрашиваемая к присоединению мощность:\s*({_NUM})\s*кВт[.]?', re.I)
_CONTRACT = re.compile(rf'Договор №\s*({_ID})', re.I)


def assignment_readings(blocks):
    headings = [b for b in blocks if re.fullmatch(r'задание на проектирование(?: объекта)?', b.text, re.I)]
    if len(headings) != 1:
        return
    title, = headings
    lines = [(s,b) for b in blocks if b.box[1] >= title.box[3] for s in b.lines]
    bounds = [i for i,(s,_) in enumerate(lines) if _ITEM.fullmatch(s)]
    items = [lines[a+1:b] for a,b in zip(bounds,bounds[1:])]
    basis = [part for part in items if part and part[0][0].casefold()=='основание для проектирования']
    if len(basis)!=1:
        return
    sources = {b.ref:b for _,b in basis[0]}
    contracts = [(m[1],b) for b in sources.values() for m in _BASIS.finditer(b.text)]
    if len(contracts)!=1 or sum(len(re.findall(r'\bдоговор\s+(?:ТП\s*)?№',b.text,re.I)) for b in sources.values())!=1:
        return
    contract, owner = contracts[0]
    for part in items:
        chunks = []
        for s,b in part:
            if s in _BULLET:
                chunks.append([])
            elif chunks:
                chunks[-1].append((s,b))
            else:
                break
        if not chunks or ' '.join(s for s,_ in chunks[0]).casefold()!='основные технико-экономические показатели объекта:':
            continue
        for bullet in chunks[1:]:
            text = ' '.join(s for s,_ in bullet)
            if m:=_MAX.fullmatch(text):
                yield contract, m[1], [title, basis[0][0][1], owner, *(b for _,b in chunks[0]+bullet)], text


def form_readings(blocks):
    # A footer belongs to the same form column. Avoid joining adjacent drawings
    # or choosing one contract from a page containing more than one form.
    ids = [b for b in blocks if re.match(r'Договор\s*№', b.text, re.I)]
    if len(ids)!=1 or not (key:=_CONTRACT.fullmatch(ids[0].text)):
        return
    footer = ids[0]
    for b in blocks:
        m = _TOTAL.fullmatch(b.text)
        if (m and 0 <= footer.box[1]-b.box[3] <= 9*b.height
                and abs(footer.box[0]-b.box[0]) <= 2*b.height):
            yield key[1], m[1], [b,footer], b.text
