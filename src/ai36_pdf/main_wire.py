"""Source proof for an assigned overhead feeder's designed and installed wire."""
from collections import defaultdict
from decimal import Decimal
import re

from .conductor_scope import NON_MAIN_WIRE
from .contracts import Candidate, FactGroup, Provenance
from .rules import normalize_length, normalize_wire_mark
from .structured_facts import _fact_from_group
from .support_identity import circuit_marks, proven_circuit

RULE = 'pdf.assignment_construction_wire.v1'
MARK, LENGTH = 'conductor.mark', 'length.wire_km'
_ASSIGNMENT = re.compile(r'\bзадание\s+на\s+проектирование\b', re.I)
_LINE = r'вл[из3]?\s*[-–]?\s*[0-9оo]+(?:[.,]\d+)?\s*к\s*в'
_BUILD = re.compile(rf'^строительство\s+(?:участка\s+)?(?={_LINE})', re.I)
_WIRE_PHRASE = r'\bпроводом\s+(?:марки\s+)?'
_MARK = r'СИП\s*[-–]?\s*\d+\s+\d+\s*[xх×]\s*\d+(?:[.,]\d+)?(?:\s*\+\s*\d+\s*[xх×]\s*\d+(?:[.,]\d+)?)*(?![\w.+/×–-]|\s*[+×/])'
_DESIGN = re.compile(_WIRE_PHRASE + rf'(?P<mark>{_MARK})(?=\s+(?:протяж[её]н|длиной)|$)', re.I)
_INSTALL = re.compile(rf'^монтаж\s+провода\s+(?P<mark>{_MARK})(?=\s|$)', re.I)
_WORK = re.compile(r'^(?:монтажные работы|ведомость объ[её]мов работ)\b', re.I)
_CLASS = re.compile(r'^(?:вл[из3]?)\s*[-–]?\s*([0-9оo]+(?:[.,]\d+)?)\s*к\s*в$', re.I)
_HEADERS = tuple(re.compile(p, re.I) for p in (
    r'№[°º]?(?:\s*п\s*/\s*п)?|поз\.?', r'наименование(?:\s+работ)?',
    r'ед\.?(?:\s*изм(?:ер(?:ения)?)?\.?)?', r'кол\.?|кол\s*-?\s*во|количество'))
_NUMBER = re.compile(r'\d+(?:[.,]\d+)?')
_NON_MAIN = re.compile(r'\b(?:отпайк\w*|демонтаж\w*|замен\w*)\b', re.I)


def _text(raw):
    return ' '.join(raw.split())


def _scope_text(raw):
    # OCR dots in abbreviations are not sentence boundaries in feeder labels.
    return re.sub(r'(?<=\d)\.(?=\s*к\s*в\b)', '', raw, flags=re.I)


def _clauses(raw):
    for part in re.split(r'[;▪•§]|[!?]|(?<!\d)\.(?=\s+[А-ЯЁ])|\n\s*\d+[.)]\s+', raw):
        yield re.sub(r'^\s*(?:\d+[.)]\s*|[-–]\s*)', '', _text(part)).rstrip(' .')


def _non_main(raw):
    return NON_MAIN_WIRE.search(raw) or _NON_MAIN.search(raw)


def _mark_key(raw):
    return normalize_wire_mark(re.sub(r'\s*\+\s*', '+', raw.replace('–', '-'))).normalized_mark.casefold()


def _assignment(pages):
    """One complete circuit from construction titles in assignment context."""
    found = defaultdict(list)
    for records in pages.values():
        headings = [r for r in records if _ASSIGNMENT.search(_text(r['text']))]
        for heading in headings:
            for r in records:
                if r['bbox_px'][1] < heading['bbox_px'][1]:
                    continue
                for clause in _clauses(r['text']):
                    if not _BUILD.match(clause) or _non_main(clause):
                        continue
                    marks = circuit_marks(_scope_text(clause))
                    if marks:
                        for mark in marks:
                            found[mark].extend((heading, r))
    primary = proven_circuit(found.keys())
    return primary, found[primary] if primary else []


def _next_line(current, records):
    """Only an unambiguous geometrical continuation of a split OCR line."""
    if current['source'] != 'ocr':
        return None
    x0, y0, x1, y1 = current['bbox_px']
    height = y1 - y0
    near = []
    for r in records:
        a, b, c, d = r['bbox_px']
        if (r['source'] == 'ocr' and b > y0 and -0.25 * height <= b - y1 <= 0.6 * height
                and 0.5 * height <= d - b <= 1.75 * height
                and abs(x0 - a) <= 2 * height and min(x1, c) > max(x0, a)):
            near.append(r)
    near.sort(key=lambda r: r['bbox_px'][1])
    if near and (len(near) == 1 or near[1]['bbox_px'][1] - near[0]['bbox_px'][1] > height / 4):
        return near[0]
    return None


def _designs(pages, assignment_pages):
    designs = []
    for key, records in pages.items():
        if key[0] in assignment_pages:
            continue  # the assignment measures intended work, not the design
        for r in records:
            for clause in _clauses(r['text']):
                clause = re.sub(r'^строительство\.\s+', 'строительство ', clause, flags=re.I)
                if not _BUILD.match(clause):
                    continue
                sources = [r]
                if re.search(r'\bпроводом(?:\s+марки)?$', clause, re.I):
                    nxt = _next_line(r, records)
                    if nxt:
                        clause += ' ' + next(_clauses(nxt['text']))
                        sources.append(nxt)
                marks = circuit_marks(_scope_text(clause))
                hits = list(_DESIGN.finditer(clause))
                if marks and hits and not _non_main(clause):
                    designs.extend((marks, hit['mark'], sources) for hit in hits)
    return designs


def _center(r, axis):
    box = r['bbox_px']
    return (box[axis] + box[axis + 2]) / 2


def _headers(records, heading):
    """Derive columns from one aligned header band, never from a drawing grid."""
    candidates = []
    for desc in records:
        x0, y0, x1, y1 = desc['bbox_px']
        if y1 > heading['bbox_px'][1] or not _HEADERS[1].fullmatch(_text(desc['text'])):
            continue
        band = [r for r in records if abs(_center(r, 1) - _center(desc, 1)) <= (y1 - y0) / 2]
        columns = [[r for r in band if pattern.fullmatch(_text(r['text']))] for pattern in _HEADERS]
        if all(len(column) == 1 for column in columns):
            cells = [column[0] for column in columns]
            xs = [_center(r, 0) for r in cells]
            if xs[0] < xs[1] < xs[2] and xs[1] < xs[3] and xs[2] != xs[3]:
                candidates.append(cells)
    return candidates[0] if len(candidates) == 1 else None


def _work_lengths(pages, primary, key, designs):
    # A voltage-only heading can be used only with the same wire designation
    # and no competing designed owner at that voltage (including partial IDs).
    unique_owner = all(marks == {primary} for marks, mark, _ in designs
                       if _mark_key(mark) == key and any(m[0] == primary[0] for m in marks))
    measurements, issues = [], []
    for records in pages.values():
        headings = [r for r in records if _WORK.match(_text(r['text']))]
        for r in records:
            desc = _text(r['text'])
            mark = _INSTALL.match(desc)
            if not mark or _mark_key(mark['mark']) != key or _non_main(desc):
                continue
            if (marks := circuit_marks(desc)) and marks != {primary}:
                continue
            preceding = [h for h in headings if h['bbox_px'][3] <= r['bbox_px'][1]]
            if not preceding:
                continue
            lowest = max(h['bbox_px'][3] for h in preceding)
            nearest = [h for h in preceding if h['bbox_px'][3] == lowest]
            if len(nearest) != 1:
                continue
            heading = nearest[0]
            tail = _WORK.sub('', _text(heading['text'])).strip(' :–-')
            short = _CLASS.fullmatch(tail)
            if circuit_marks(tail) != {primary} and not (unique_owner and short and
                    short[1].lower().replace('о', '0').replace('o', '0').replace(',', '.') == primary[0]):
                continue
            headers = _headers(records, heading)
            if not headers:
                issues.append([r, heading])
                continue
            xp, xd, xu, xq = [_center(h, 0) for h in headers]
            width = abs(xu - xq) / 2
            x0, y0, x1, y1 = r['bbox_px']
            if not (xp < x0 < xd and x1 < min(xu, xq) - width):
                issues.append([r, heading, *headers])
                continue
            aligned = [cell for cell in records if y0 <= _center(cell, 1) <= y1]
            positions = [c for c in aligned if abs(_center(c, 0) - xp) < (x0 - xp) / 2]
            units = [c for c in aligned if abs(_center(c, 0) - xu) < width]
            quantities = [c for c in aligned if abs(_center(c, 0) - xq) < width]
            if not (len(positions) == len(units) == len(quantities) == 1
                    and positions[0]['text'].strip().isdecimal()
                    and _NUMBER.fullmatch(quantities[0]['text'].strip())):
                issues.append([heading, *headers, r, *positions, *units, *quantities])
                continue
            qty, unit = quantities[0]['text'].strip(), units[0]['text'].strip()
            try:
                length = normalize_length(qty, unit)
            except ValueError:
                issues.append([heading, *headers, r, *positions, *units, *quantities])
                continue
            if length.value > 0:
                measurements.append((length.value, qty, [heading, *headers, r, *positions, *units, *quantities]))
            else:
                issues.append([heading, *headers, r, *positions, *units, *quantities])
    return measurements, issues


def add_main_wire(extracted, records, facts, bindings, review, sheet_profile, primary, row, columns):
    """Fill only the registered owner's two fields; do not reroute other proposals."""
    from .semantic_mapping import _candidate_from_dict

    if not primary or not all(primary) or not any(e['entity_id'] == 'line:1' for e in facts['entities']):
        return
    pages = defaultdict(list)
    for r in records.values():
        if (r['source'] in {'ocr', 'native_text'} and (box := r.get('bbox_px'))
                and box[0] < box[2] and box[1] < box[3]):
            pages[r['page'], r['source']].append(r)
    assigned, assignment = _assignment(pages)
    if assigned != primary:
        return
    designs = _designs(pages, {r['page'] for r in assignment})
    main = [(mark, sources) for marks, mark, sources in designs if marks == {primary}]
    if not main:
        return
    page_meta = {p['page']: p for p in extracted['pages']}

    def unique(refs):
        return list({r['evidence_id']: r for r in refs}.values())

    def candidate(field, raw, value, unit, role, sources):
        proof = []
        for r in unique(sources):
            page = page_meta[r['page']]
            native = r['source'] == 'native_text'
            proof.append(Provenance(extracted['document']['sha256'], r['page'], tuple(r['bbox_px']),
                                    'direct_text' if native else 'ocr',
                                    'PyMuPDF' if native else page['ocr'].get('engine'),
                                    {'evidence_id': r['evidence_id'], 'rule_id': RULE, 'source_text': r['text']},
                                    page['render']['dpi']))
        return Candidate(raw, value, unit, field.replace('.', '_'), role, tuple(proof), None, None)

    def install(field, added, key):
        # Preserve other admissible readings. A distinct reading is not
        # displaced simply because this matcher also located a source.
        existing = next((f for f in facts['facts'] if f['entity_id'] == 'line:1' and f['field_key'] == field), None)
        prior = tuple(_candidate_from_dict(c) for c in existing['candidates']) if existing else ()
        combined = tuple(added) + tuple(c for c in prior if c not in added)
        conflict = len({key(c.normalized_value) for c in combined}) != 1
        fact = _fact_from_group(FactGroup(field, 'line:1', combined, 'conflict' if conflict else 'selected',
                                         rule_id=RULE, selected_candidate_index=None if conflict else 0))
        if existing:
            facts['facts'][facts['facts'].index(existing)] = fact
        else:
            facts['facts'].append(fact)
        col = columns.get(field)
        cell = f'{col}{row}'
        registered = sheet_profile.get('header_paths', {})
        if (col in registered and cell in sheet_profile.get('allowed_write_cells', ())
                and not any(b['sheet'] == review['sheet'] and b['cell'] == cell for b in bindings['bindings'])):
            bindings['bindings'].append(dict(fact_id=fact['fact_id'], entity_id='line:1', sheet=review['sheet'],
                                             cell=cell, row=row, row_role='conductor',
                                             semantic_header_path=registered[col]))
        return not conflict

    decisions = review['assignment_construction_wire'] = {'rule_id': RULE, 'circuit': primary}
    marks = [candidate(MARK, raw, raw, None, 'working_plan', assignment + source) for raw, source in main]
    proven_mark = install(MARK, marks, _mark_key)
    decisions[MARK] = 'selected' if proven_mark else 'competing_main_wire_marks'
    if not proven_mark:
        return
    measured, issues = _work_lengths(pages, primary, _mark_key(main[0][0]), designs)
    decisions[LENGTH] = {'row_refs': [[r['evidence_id'] for r in row] for _, _, row in measured],
                         'ambiguous_row_refs': [[r['evidence_id'] for r in row] for row in issues]}
    if issues or not measured:
        decisions[LENGTH]['status'] = 'ambiguous_installation_row' if issues else 'installation_row_unproven'
        return
    # The design identifies the article/owner; no design length or route value
    # participates in this measurement.
    design_source = unique([r for _, rs in main for r in rs])
    lengths = [candidate(LENGTH, raw, float(value), 'km', 'working_schedule', sources + assignment + design_source)
               for value, raw, sources in measured]
    decisions[LENGTH]['status'] = ('selected' if install(LENGTH, lengths, lambda v: Decimal(str(v)))
                                   else 'competing_installation_lengths')
