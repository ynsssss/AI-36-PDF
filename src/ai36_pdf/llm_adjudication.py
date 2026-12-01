"""Build closed review packets for unresolved evidence and validate decisions.

The deterministic stages decide what they can. Whatever remains — conflicting
readings, damaged text, possible duplicate sections — is sent to a model as a
closed packet. The model may only choose among the supplied candidates, state a
relation between them, or declare the item unresolved. It never writes the
workbook; this module returns a reviewed fact for the normal mapping step.
"""
from __future__ import annotations

import hashlib
import json
import re
from decimal import Decimal, InvalidOperation

RELATIONS = ('choose', 'refined', 'different', 'unresolved')
CONFIDENCE = ('high', 'medium', 'low')

# A packet kind fixes which relations make sense. ``difference`` has no
# ``refined``: two genuinely different readings cannot be merged by declaring
# one a refinement of the other.
_ALLOWED = {
    'conflict': ('choose', 'refined', 'different', 'unresolved'),
    'difference': ('choose', 'different', 'unresolved'),
    'duplicate': ('refined', 'different', 'unresolved'),
    'damaged': ('choose', 'different', 'unresolved'),
}


class PacketError(ValueError):
    """A case cannot be turned into a safe, self-contained packet."""


def _norm(text):
    return re.sub(r'\s+', ' ', str(text or '')).strip().casefold().replace('ё', 'е')


def _number(value):
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return Decimal(str(value))
    try:
        return Decimal(str(value).strip().replace(' ', '').replace(',', '.'))
    except InvalidOperation:
        return None


def _same_value(left, right):
    left_num, right_num = _number(left), _number(right)
    if left_num is not None and right_num is not None:
        return left_num == right_num
    return _norm(left) == _norm(right)


def _packet_id(case, candidates):
    payload = json.dumps(
        {'case': case.get('case_id'), 'kind': case.get('kind'),
         'field': case.get('field'), 'owner': case.get('owner'),
         'candidates': [(c['id'], c['raw'] or c['value']) for c in candidates]},
        ensure_ascii=False, sort_keys=True, default=str)
    return 'pkt-' + hashlib.sha256(payload.encode()).hexdigest()[:16]


def build_packets(cases):
    """Validate cases and return self-contained packets.

    Each case supplies candidates and, where possible, the literal source text
    for their refs. The builder assigns stable candidate ids, checks that every
    candidate carries evidence, and records the relations the packet allows.
    """
    packets = []
    for case in cases:
        kind = case.get('kind')
        if kind not in _ALLOWED:
            raise PacketError(f'Неизвестный тип пакета: {kind!r}')
        if not case.get('field'):
            raise PacketError('В пакете не указано поле.')
        raw_candidates = list(case.get('candidates') or ())
        if len(raw_candidates) < 2:
            raise PacketError('Для решения нужно не менее двух вариантов.')
        sources = dict(case.get('sources') or {})
        candidates = []
        for index, item in enumerate(raw_candidates, 1):
            value = item.get('value')
            if value is None or str(value).strip() == '':
                raise PacketError('Вариант без значения.')
            refs = list(dict.fromkeys(item.get('refs') or ()))
            if not refs:
                raise PacketError('Вариант без ссылки на источник.')
            candidates.append({
                'id': item.get('id') or f'c{index}',
                'value': value,
                'unit': item.get('unit'),
                'raw': item.get('raw') or '',
                'page': item.get('page'),
                'refs': refs,
                'note': item.get('note'),
            })
        ids = [c['id'] for c in candidates]
        if len(set(ids)) != len(ids):
            raise PacketError('Идентификаторы вариантов повторяются.')
        refs = list(dict.fromkeys(ref for c in candidates for ref in c['refs']))
        packets.append({
            'id': _packet_id(case, candidates),
            'case_id': case.get('case_id'),
            'kind': kind,
            'field': case.get('field'),
            'owner': case.get('owner'),
            'sheet': case.get('sheet'),
            'question': case.get('question') or '',
            'candidates': candidates,
            'refs': refs,
            'sources': {ref: sources[ref] for ref in refs if ref in sources},
            'allowed_relations': list(_ALLOWED[kind]),
        })
    return packets


def _reject(response, reasons):
    return {'status': 'rejected', 'reasons': reasons, 'decision': response, 'fact': None}


def _candidate(packet, response):
    chosen = response.get('chosen')
    if isinstance(chosen, int) and not isinstance(chosen, bool):
        chosen = f'c{chosen}'
    by_id = {c['id']: c for c in packet['candidates']}
    if isinstance(chosen, str) and chosen in by_id:
        return by_id[chosen]
    value = response.get('value')
    if value is not None:
        matches = [c for c in packet['candidates'] if _same_value(c['value'], value)]
        if len(matches) == 1:
            return matches[0]
    return None


def _literal_in(candidate, source):
    raw = candidate.get('raw')
    if raw and _norm(raw) in _norm(source):
        return True
    return _norm(candidate.get('value')) in _norm(source)


def validate_decision(packet, response):
    """Check a model decision against its packet.

    A decision is accepted only when it names an allowed relation, cites known
    evidence, and — for a chosen value — the cited source literally contains the
    candidate. The returned fact is evidence-only; it is never written here.
    """
    if not isinstance(response, dict):
        return _reject(response, ['Ответ модели не является объектом.'])
    reasons = []
    relation = response.get('relation')
    if relation not in packet.get('allowed_relations', ()):
        reasons.append(f'Недопустимое отношение: {relation!r}.')
    reason = response.get('reason')
    if not isinstance(reason, str) or not reason.strip():
        reasons.append('Не указано обоснование.')
    confidence = response.get('confidence')
    if confidence not in CONFIDENCE:
        reasons.append('Не указана достоверность.')
    evidence = list(response.get('evidence_refs') or ())
    if not evidence:
        reasons.append('Не указаны ссылки на источник.')
    unknown = [ref for ref in evidence if ref not in packet.get('refs', ())]
    if unknown:
        reasons.append('Ссылки отсутствуют в пакете: ' + ', '.join(unknown))
    if reasons:
        return _reject(response, reasons)

    if relation == 'unresolved':
        return {'status': 'unresolved', 'reasons': [], 'decision': response, 'fact': None}

    if relation == 'different':
        ids = list(response.get('candidate_ids') or ())
        known = {c['id']: c for c in packet['candidates']}
        if len(set(ids)) < 2 or not set(ids) <= set(known):
            return _reject(response, ['Для отношения «разные» нужны два известных варианта.'])
        unsupported = [cid for cid in dict.fromkeys(ids)
                       if not any(ref in known[cid]['refs'] for ref in evidence)]
        if unsupported:
            return _reject(response, ['Ссылки не подтверждают вариант: ' + ', '.join(unsupported)])
        return {'status': 'accepted', 'reasons': [], 'decision': response,
                'relation': 'different', 'fact': None}

    candidate = _candidate(packet, response)
    if candidate is None:
        return _reject(response, ['Выбранный вариант не найден в пакете.'])
    if response.get('value') is not None and not _same_value(response['value'], candidate['value']):
        return _reject(response, ['Значение не совпадает с выбранным вариантом.'])
    cited = [ref for ref in evidence if ref in candidate['refs']]
    if not cited:
        return _reject(response, ['Ссылки не подтверждают выбранный вариант.'])
    verified = [ref for ref in cited
                if ref in packet.get('sources', {})
                and _literal_in(candidate, packet['sources'][ref])]
    if not verified:
        return _reject(response, ['Цитата не содержит выбранного значения.'])
    fact = {
        'field': packet['field'],
        'value': candidate['value'],
        'unit': candidate.get('unit'),
        'raw': candidate.get('raw') or str(candidate['value']),
        'refs': list(dict.fromkeys(verified)),
        'page': candidate.get('page'),
        'packet_id': packet['id'],
        'candidate_id': candidate['id'],
        'relation': relation,
        'reason': reason.strip(),
        'confidence': confidence,
    }
    return {'status': 'accepted', 'reasons': [], 'decision': response,
            'relation': relation, 'fact': fact}


_INFERRED = (
    ('именованный и безымянный', 'duplicate'),
)
_LENGTH = re.compile(r'(\d+(?:[.,]\d+)?)\s*(км|м)\b', re.I)
_CORE = r'\d+\s*[хx×]\s*\d+(?:[.,]\d+)?'
_SIP = re.compile(rf'СИП-?(?:\s*[124][Аа]?)?\s*{_CORE}(?:\s*\+\s*{_CORE})*', re.I)
_CORE_ANY = r'\d+\s*[хx×ģ»]\s*\d+(?:[.,]\d+)?'
_SIP_ANY = re.compile(rf'СИП-?(?:\s*[124][Аа]?)?\s*{_CORE_ANY}(?:\s*\+\s*{_CORE_ANY})*', re.I)
_MARKISH = re.compile(r'\b(?:СИП|ВЛЗ|ВЛИ)\b|мм\s*[2²]', re.I)


def _infer(texts, reason):
    """Infer a case kind from the readings themselves, not from the wording.

    The note reason can be vague or stale (a mark conflict inherited the
    duplicate-feeder reason), so the literal readings decide first.
    """
    if texts and all(_MARKISH.search(text) for text in texts):
        return 'difference'
    if texts and all(_length(text) is not None for text in texts):
        return 'conflict'
    text = _norm(reason)
    for needle, kind in _INFERRED:
        if needle in text:
            return kind
    return None


def _length(text):
    match = _LENGTH.search(text)
    if not match:
        return None
    value = float(match.group(1).replace(',', '.'))
    return value if match.group(2).casefold() == 'км' else value / 1000


def _page(ref):
    match = re.match(r'p(\d+):', ref)
    return int(match.group(1)) if match else None


def collect_cases(notes, index):
    """Turn unresolved notes with two or more literal readings into cases.

    This is deliberately conservative: every reading must carry its own refs
    and the field must be inferable from the literal text or the stated reason.
    A reading assembled from several OCR blocks keeps all of its refs. Anything
    ambiguous stays a note.
    """
    cases = []
    for number, note in enumerate(notes or ()):
        grouped = note.get('readings')
        if isinstance(grouped, list) and len(grouped) >= 2:
            texts = [str(item.get('raw') or '').strip() for item in grouped]
            groups = [list(item.get('refs') or ()) for item in grouped]
        else:
            texts = [part.strip() for part in str(note.get('text') or '').split('; ')]
            groups = [[ref] for ref in note.get('refs') or ()]
        if (len(texts) < 2 or len(texts) != len(groups)
                or any(not text or not refs for text, refs in zip(texts, groups))):
            continue
        kind = _infer(texts, note.get('reason'))
        if kind is None:
            continue
        if kind == 'duplicate':
            field, unit = 'route.identity', None
        elif kind == 'conflict':
            field, unit = 'length.route_km', 'км'
        else:
            field, unit = 'conductor.mark', None
        candidates, sources = [], {}
        for text, refs in zip(texts, groups):
            if field == 'length.route_km':
                value = _length(text)
            elif field == 'conductor.mark':
                found = _SIP.search(text)
                value = found.group(0) if found else text
            else:
                value = text
            if value is None:
                candidates = []
                break
            candidates.append({'value': value, 'unit': unit, 'raw': text,
                               'page': _page(refs[0]), 'refs': refs})
            for ref in refs:
                if ref in index and index[ref].get('text'):
                    sources[ref] = index[ref]['text']
        if len(candidates) < 2:
            continue
        owner = note.get('owner')
        sheet = ('ВЛ-0,4кВ' if '0,4 кВ' in str(owner) or '0.4кВ' in str(owner)
                 else 'ВЛ-6-10кВ' if '10 кВ' in str(owner) else None)
        question = {
            'duplicate': f'Один ли это участок: {owner}?',
            'difference': f'Какое значение относится к строке: {owner}?',
            'conflict': f'Какая протяжённость участка: {owner}?',
        }[kind]
        cases.append({'case_id': f'note-{number}', 'kind': kind, 'field': field,
                      'owner': owner, 'sheet': sheet, 'question': question,
                      'candidates': candidates, 'sources': sources})
    return cases


def _mark_key(text):
    value = _norm(text)
    value = re.sub(r'(?<=\d)\s*[ģ»]\s*(?=\d)', '×', value)
    value = re.sub(r'\s*[хx×]\s*', '×', value)
    value = re.sub(r'\s*\+\s*', '+', value)
    value = re.sub(r'(?<=\d)[.,](?=\d)', ',', value)
    return value.replace('мм2', '').replace('мм²', '').strip(' ;,.')


def collect_fact_cases(facts, index):
    """Add a case for a withheld conductor mark and its clean longer readings.

    The damaged fact is a complete reading of its own row. A clean reading that
    adds a conductor is a different mark, not a repair, so the pair is sent for
    a relation decision instead of being merged.
    """
    clean = {}
    for ref, rec in index.items():
        if rec.get('method') not in {'native_text', 'ocr'}:
            continue
        text = rec.get('text')
        if not isinstance(text, str) or any(ch in text for ch in ('ģ', '»')):
            continue
        for match in _SIP_ANY.finditer(text):
            raw = ' '.join(match.group(0).split())
            key = _mark_key(raw)
            if '×' not in key:
                continue
            entry = clean.setdefault(key, {'raw': raw, 'refs': []})
            if ref not in entry['refs']:
                entry['refs'].append(ref)
    cases = []
    for fact in facts or ():
        if fact.get('role') != 'conductor.mark' or not fact.get('withheld_reason'):
            continue
        base = _mark_key(fact.get('value'))
        if '×' not in base:
            continue
        longer = {key: info for key, info in clean.items() if key.startswith(base + '+')}
        if not longer:
            continue
        refs = list(fact.get('refs') or ())
        candidates = [{'value': fact.get('value'), 'unit': None,
                       'raw': fact.get('raw') or fact.get('value'),
                       'page': _page(refs[0]) if refs else None,
                       'refs': refs,
                       'note': 'исходное чтение, содержит повреждённый символ'}]
        sources = {ref: index[ref]['text'] for ref in refs
                   if ref in index and index[ref].get('text')}
        for info in longer.values():
            candidates.append({'value': info['raw'], 'unit': None, 'raw': info['raw'],
                               'page': _page(info['refs'][0]), 'refs': info['refs'],
                               'note': 'чистое чтение, содержит дополнительный провод'})
            for ref in info['refs']:
                if ref in index and index[ref].get('text'):
                    sources[ref] = index[ref]['text']
        owner = fact.get('owner')
        cases.append({
            'case_id': 'fact-' + hashlib.sha256(
                repr((fact.get('owner_id'), fact.get('value'))).encode()).hexdigest()[:12],
            'kind': 'difference',
            'field': 'conductor.mark',
            'owner': owner,
            'sheet': fact.get('sheet'),
            'question': f'Какая марка провода относится к строке: {owner}?',
            'candidates': candidates,
            'sources': sources,
        })
    return cases
