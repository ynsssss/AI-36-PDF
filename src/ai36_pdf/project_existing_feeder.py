"""Existing overhead feeders named in both a branch origin and a separate pole label.

The proof is for the feeder, never a crosswalk between pole numbers or a
project-wide choice of supply centre. Only the consumed source lines count.
"""
import hashlib
import re
from collections import defaultdict


_CIRCUIT = (r'ВЛ\s*[-–]?\s*(?P<kv>\d+(?:[.,]\d+)?)\s*кВ\s+'
            r'ф(?:идер)?\s*\.?\s*(?P<num>\d+)\s+ПС\s+(?P<station>«[^«»\n]+»|[А-ЯЁа-яё-]+)')
_ORIGIN = re.compile(r'существующей\s+(?:опоры|оп\.)\s*№?\s*\d+\s+' + _CIRCUIT, re.I)
_LABEL = re.compile(r'(?:сущ\.|существующая)\s*(?:оп\.|опора)\s*№?\s*\d+\s+' + _CIRCUIT, re.I)


def _key(hit):
    return hit['num'], ('ПС ' + hit['station']).casefold()


_ASSIGNMENT = re.compile(r'задание на проектирование(?: объекта)?', re.I)
_INDICATORS = re.compile(r'(?:основные )?технико[-–]экономические показатели объекта\s*:', re.I)
_ASSIGNMENT_CHAIN = re.compile(
    r'(?:ПС\s+(?P<prefix>«[^«»\n]+»|[А-ЯЁа-яё-]+)\s+)?'
    + _CIRCUIT.replace('ВЛ', '(?:ВЛ|ВКЛ)', 1)
    + r'(?:\s+проектируемая опора от проектируемой (?:С|К)ТП)?[.;]?', re.I)


def assignment_supply_notes(routes, index):
    """Contrast two readings within one assignment; do not identify a common asset."""
    by_page = defaultdict(list)
    for ref, rec in index.items():
        if rec.get('method') == 'native_text' and rec.get('box'):
            by_page[rec['page']].append((ref, rec))
    for blocks in by_page.values():
        blocks.sort(key=lambda pair: (pair[1]['box'][1], pair[1]['box'][0]))
        titles = [i for i, (_, b) in enumerate(blocks)
                  if _ASSIGNMENT.fullmatch(' '.join(b['text'].split()))]
        if len(titles) != 1:
            continue
        title = titles[0]
        lines = [(ref, i, text.strip()) for ref, b in blocks[title+1:]
                 for i, text in enumerate(b['text'].splitlines()) if text.strip()]
        headers = [i for i, (_, _, text) in enumerate(lines) if i and _INDICATORS.fullmatch(text)
                   and re.fullmatch(r'\d+[.)]', lines[i-1][2])]
        works = [i for i, (_, _, text) in enumerate(lines) if text.casefold() == 'строительно-монтажные работы:']
        if len(headers) != 1 or len(works) != 1 or works[0] <= headers[0]:
            continue
        tep = []
        for ref, _, text in lines[headers[0]+1:works[0]]:
            if re.match(r'^\d+[.)](?:\s|$)', text):
                break
            hit = _ASSIGNMENT_CHAIN.fullmatch(text)
            if hit and (not hit['prefix'] or hit['prefix'].casefold() == hit['station'].casefold()):
                tep.append((hit, ref, text))
        # Only use a branch start independently parsed from an explicit work
        # clause in this section, never a matching stamp on another page.
        work_lines = set()
        for ref, line_no, text in lines[works[0]+1:]:
            if re.match(r'^\d+[.)](?:\s|$)', text):
                break
            work_lines.add((ref, line_no))
        origins = []
        for route in routes:
            if route.get('scope') != 'explicit_statement' or route['sheet'] != 'ВЛ-6-10кВ':
                continue
            for s in route['source_spans']:
                ref, start, end = s['ref'], s['start_line'], s['end_line_exclusive']
                if not all((ref, i) in work_lines for i in range(start, end)):
                    continue
                clause = ' '.join(' '.join(index[ref]['text'].splitlines()[start:end]).split())
                parts = re.split(r'\bот\b|\bдо\b', clause, flags=re.I)
                hit = _ORIGIN.fullmatch(parts[1].strip()) if len(parts) == 3 else None
                if hit and clause in route['source_clauses']:
                    origins.append((hit, ref, hit[0]))
        if len(tep) != 1 or len(origins) != 1:
            continue
        (a, ar, at), (b, br, bt) = tep[0], origins[0]
        if (a['num'] == b['num'] and a['kv'].replace(',', '.') == b['kv'].replace(',', '.')
                and a['station'].strip('«»').casefold() != b['station'].strip('«»').casefold()):
            yield {'code': 'assignment_supply_disagreement', 'owner': 'Задание на проектирование',
                   'text': f'В показателях объекта: «{at}».\nВ описании начала ответвления: «{bt}».',
                   'reason': 'В задании названы разные ПС. Для поля «Центр питания» значение не выбрано; проверьте схему питания.',
                   'refs': list(dict.fromkeys([blocks[title][0], lines[headers[0]][0], ar, lines[works[0]][0], br])),
                   'readings': [{'role':'assignment_indicators','ref':ar,'quote':at},
                                {'role':'branch_origin','ref':br,'quote':bt}]}


def collect_existing_feeders(digest, routes, index):
    labels = defaultdict(list)
    for ref, rec in index.items():
        if rec['method'] != 'native_text':
            continue
        hit = _LABEL.fullmatch(' '.join(rec['text'].split()))
        if hit:
            labels[_key(hit)].append((float(hit['kv'].replace(',','.')), ref))
    feeders = {}
    for r in routes:
        if r.get('scope') != 'explicit_statement' or r['sheet'] != 'ВЛ-6-10кВ':
            continue
        origins = []
        for span in r['source_spans']:
            ref = span['ref']
            rec = index[ref]
            lines = rec['text'].splitlines()[span['start_line']:span['end_line_exclusive']]
            clause = ' '.join(' '.join(lines).split())
            parts = re.split(r'\bот\b|\bдо\b', clause, flags=re.I)
            hit = _ORIGIN.fullmatch(parts[1].strip()) if len(parts)==3 else None
            if not hit or rec['method'] != 'native_text' or clause not in r['source_clauses']:
                break
            key, kv = _key(hit), float(hit['kv'].replace(',','.'))
            if ('ф.' + key[0],key[1],kv) != (r['feeder'].casefold(),r['supply'].casefold(),r['voltage']):
                break
            origins.append((ref,hit[0]))
        else:
            if not origins:
                continue
            number, station = r['feeder'], r['supply']
            kv = r['voltage']
            matches = labels[(number.removeprefix('ф.'),station.casefold())]
            if {v for v,_ in matches} != {kv}:
                continue
            origin_pages = {index[ref]['page'] for ref,_ in origins}
            corroborating = [ref for _,ref in matches if index[ref]['page'] not in origin_pages]
            if not corroborating:
                continue
            identity = (digest,station.casefold(),number,kv)
            fid = 'existing-feeder:' + hashlib.sha256(repr(identity).encode()).hexdigest()[:20]
            feeder = feeders.setdefault(fid,dict(id=fid,kind='ВЛ',voltage_kv=kv,
                designation=f'ВЛ {kv:g} кВ {number} {station}',route_ids=[],refs=[],readings=[]))
            feeder['route_ids'].append(r['id'])
            for ref, text in origins + [(ref,index[ref]['text'].strip()) for ref in corroborating]:
                if ref not in feeder['refs']:
                    feeder['refs'].append(ref)
                if text not in feeder['readings']:
                    feeder['readings'].append(text)
    return list(feeders.values())
