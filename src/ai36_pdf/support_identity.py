"""Exact comparison keys for local support labels, never global IDs."""
import re
from collections import defaultdict

_PREFIX = r'(?:№°?|N[°oº]?|оп(?:ора|оры|оре|ору)?\.)'
_NUMBER = r'[0-9]+(?:\s*/\s*[0-9]+)*'
_LOCAL = re.compile(rf'(?:{_PREFIX}\s*)?(?P<number>{_NUMBER})', re.I)
# A spaced `/.` can begin the next OCR word (e.g. `№44 /.2 КТП`),
# but `/2` and even `/ 2` belong to the support number itself.
_END = r'(?!\w|\s*/\s*\d|[.,]\d)'
_RANGE_SEPARATOR = rf'\s*[-–—−]\s*(?:{_PREFIX}\s*)?'
_MENTION = rf'(?P<number>{_NUMBER})(?:{_RANGE_SEPARATOR}(?P<last>{_NUMBER}))?{_END}(?!{_RANGE_SEPARATOR}[0-9])'
SUPPORT_MENTION = re.compile(rf'(?<!\w){_PREFIX}\s*{_MENTION}', re.I)
_EXPLICIT = re.compile(rf'\bоп(?:ор[аыуе]|\.)\s*(?:{_PREFIX}\s*)?{_MENTION}', re.I)
_LEGACY_LINE = re.compile(r'\b(?:вли?|вкл|кл)\s*[-–]?\s*([0-9оo]+(?:[.,][0-9]+)?)\s*к[вb]\s*(л|ф)\s*\.?\s*([0-9]+)\b', re.I)
_LINE = re.compile(r'\b(вли?|вкл|кл)\s*[-–]?\s*([0-9оo]+(?:[.,][0-9]+)?)\s*к[вb]\s*(л|ф)\s*[.\-–]?\s*([0-9]+)(?![\d/])', re.I)
_SUPPLY = re.compile(r"\s*['«\"]?\s*(КТП|СТП|ПС)\s*(?:[-–]\s*)?(?:№\s*)?"
                     r'([0-9]+(?:[/-][0-9]+)*(?!\w)|[А-ЯЁ][а-яё]+(?:-[0-9]+)?\b(?!(?:\s*[-–])))', re.I)
_SUPPORT_LINE_ALIAS = re.compile(r'\s*(?:ВЛ\s+)?([лф])\s*\.\s*([0-9]+)\b', re.I)


def support_number(value):
    match = _LOCAL.fullmatch(value.strip()) if isinstance(value, str) else None
    return re.sub(r'\s+', '', match['number']) if match else None


def drawing_label(number):
    """Canonical export spelling of a proven local number, never a new identity."""
    return f'№{number}' if number else None


def support_mentions(text):
    return _individual_mentions(text, SUPPORT_MENTION, _EXPLICIT)


def explicit_support_mentions(text):
    return _individual_mentions(text, _EXPLICIT)


def _individual_mentions(text, *patterns):
    ranges = [m.span() for m in SUPPORT_MENTION.finditer(text) if m['last']]
    ranges += [m.span() for m in _EXPLICIT.finditer(text) if m['last']]
    return {re.sub(r'\s+', '', m['number']) for pattern in patterns for m in pattern.finditer(text)
            if not m['last'] and not any(start <= m.start() < end for start, end in ranges)}


def support_ranges(text):
    """Keep the literal range and both endpoints, without expanding it."""
    ranges = {}
    for pattern in (_EXPLICIT, SUPPORT_MENTION):
        for m in pattern.finditer(text):
            if m['last']:
                ranges.setdefault(m.span('number'), (m.group(), support_number(m['number']), support_number(m['last'])))
    return list(ranges.values())


def range_endpoint_mentions(text):
    """Endpoints named only by a literal range, never individual supports.

    ``№99–102`` proves knowledge of a span, not that a support numbered 99 or
    102 exists.  An endpoint that is also written as an individual label is
    removed here and stays an ordinary mention.
    """
    endpoints = {number for _, start, last in support_ranges(text) for number in (start, last)}
    return endpoints - support_mentions(text) - explicit_support_mentions(text)


def legacy_line_marks(text):
    return {(m[1].casefold().replace('о', '0').replace('o', '0').replace(',', '.'),
             m[2].casefold(), str(int(m[3]))) for m in _LEGACY_LINE.finditer(text)}



def line_marks(text):
    marks = set()
    for match in _LINE.finditer(text):
        supply = _SUPPLY.match(text, match.end())
        marks.add((match[2].casefold().replace('о', '0').replace('o', '0').replace(',', '.'),
                   match[1].casefold(), match[3].casefold(), str(int(match[4])),
                   supply[1].casefold() if supply else '', supply[2].casefold() if supply else ''))
    return marks


def support_line_aliases(text, number):
    """An immediately apposed circuit label, not a distant supply-chain reference."""
    return {(alias[1].casefold(), str(int(alias[2]))) for match in _EXPLICIT.finditer(text)
            if not match['last'] and re.sub(r'\s+', '', match['number']) == number
            and (alias := _SUPPORT_LINE_ALIAS.match(text, match.end()))}


# Parent scope is independent of the legacy line-write guard.
_CLASS = r'(вл[из]?|вкл|кл)\s*[-–]?\s*([0-9оo]+(?:[.,][0-9]+)?)\s*к[вb]'
_FEEDER = r'\s*(л|ф)\s*[.\-–]?\s*([0-9]+)(?![\w/])'
_CIRCUIT = re.compile(r'\b' + _CLASS + _FEEDER, re.I)
_CLASS_ONLY = re.compile(r'\b' + _CLASS + r'\s+от\s*$', re.I)
_APPOSITION = re.compile(r'\s*(?:существующ\w*\s+)?(?:[,:(]\s*)?', re.I)
_SHORT = re.compile(_FEEDER.replace('(л|ф)', r'(л|ф|/)', 1), re.I)
_PARENT_SUPPLY = re.compile(
    r"\s*['\"]?\s*((?i:КТП|СТП|ПС))\s*(?:[-–]\s*)?(?:№\s*)?"
    r'(?:["«]([^"»\n]+)["»]|([0-9]+(?:[/-][0-9]+)*(?![\w/-])|'
    r'[А-ЯЁа-яё][А-ЯЁа-яё0-9-]*(?:[ \t]+(?!(?i:до|от|с|со|на|в|для|по|и)\b)[А-ЯЁа-яё0-9-]+)*))')


def _supply(text, end):
    m = _PARENT_SUPPLY.match(text, end)
    if not m or (m[1].casefold() != 'пс' and not re.fullmatch(r'\d+(?:[/-]\d+)*', m[2] or m[3])):
        return '', ''
    return m[1].casefold(), ' '.join((m[2] or m[3]).casefold().split())


def _circuit_key(line, voltage, role, number, supply):
    voltage = voltage.casefold().replace('о', '0').replace('o', '0').replace(',', '.')
    return voltage, line.casefold(), 'л' if role == '/' else role.casefold(), str(int(number)), *supply


def circuit_marks(text):
    return {_circuit_key(*m.groups(), _supply(text, m.end())) for m in _CIRCUIT.finditer(text)}


def support_circuit_marks(text, number):
    """Only apposed evidence, never another label or an isolated page heading."""
    marks = set()
    for m in _EXPLICIT.finditer(text):
        if m['last'] or support_number(m['number']) != number:
            continue
        start = _APPOSITION.match(text, m.end()).end()
        if full := _CIRCUIT.match(text, start):
            marks.add(_circuit_key(*full.groups(), _supply(text, full.end())))
        elif short := _SHORT.match(text, start):
            line = _CLASS_ONLY.search(text[:m.start()])
            marks.add(_circuit_key(*(line.groups() if line else ('', '')),
                                   *short.groups(), _supply(text, short.end())))
    return marks


def agrees_with_circuit(mark, circuit):
    return len(mark) == len(circuit) and all(not value or value == expected for value, expected in zip(mark, circuit))


def proven_circuit(marks):
    complete = {mark for mark in marks if len(mark) == 6 and all(mark)}
    if len(complete) == 1:
        key = next(iter(complete))
        if all(agrees_with_circuit(mark, key) for mark in marks):
            return key


_NUMBERED_SUPPORT_TABLE = re.compile(
    r'№\s*п\s*/\s*п\s*\nНомер (?P<line>ВЛИ?|ВЛЗ|ВКЛ|КЛ)[ -]*'
    r'(?P<voltage>\d+(?:[.,]\d+)?)\s*кВ\s*\nНомер КТП\s*\nНомер опоры'
    r'\s*\n(?P<rows>.+)', re.I | re.S)


def support_record_marks(record, number, primary=None):
    """Read apposition or a literal support/feeder/supply table intersection."""
    value = record['text']
    marks = support_circuit_marks(value, number)
    table = _NUMBERED_SUPPORT_TABLE.fullmatch(value.strip()) if record['source'] == 'native_text' else None
    if not table:
        return marks
    cells = [cell.strip() for cell in table['rows'].splitlines()]
    # Composite native blocks have no subcell boxes. Multiple rows could be
    # serialized column-first, so only a single complete data row is safe.
    if len(cells) != 4:
        return marks
    index, feeder, supply, label = cells
    supply = re.fullmatch(r'КТП\s*[-–]?\s*(\d+(?:[/-]\d+)*)', supply, re.I)
    if not index.isdecimal() or not feeder.isdecimal() or not supply or support_number(label) != number:
        return marks
    circuit = _circuit_key(table['line'], table['voltage'], 'л', feeder, ('ктп', supply[1]))
    if primary and circuit[1] == 'вли' and primary[1] == 'вл' and circuit[0] == '0.4' \
            and circuit[:1] + circuit[2:] == primary[:1] + primary[2:]:
        # The inventory column qualifies the construction; the operational
        # designation (voltage, line number and KTP) is identical.
        circuit = primary
    marks.add(circuit)
    return marks


def support_local_source(record, number):
    """Evidence for an object, not for its owning feeder."""
    value = record['text']
    return (number in explicit_support_mentions(value)
            or bool(support_record_marks(record, number))
            or (record['source'] in {'ocr', 'visual_review'} and support_number(value) == number))


def wrapped_ktp_support_refs(records, number, circuit):
    """Exact OCR refs for a construction clause split before the KTP number.

    Semantic replay groups these refs by the same partial key, so admitting
    even one ref requires proving every record that can produce that key.
    Do not rewrite the OCR, infer a missing supply, or use page-level context.
    """
    if not all(circuit) or circuit[-2] != 'ктп':
        return {}
    partial = (*circuit[:4], '', '')
    ocr = defaultdict(list)
    for record in records.values():
        if record['source'] == 'ocr':
            ocr[record['page']].append(record)
    proven = {}
    for ref, head in records.items():
        value = head['text']
        local = support_record_marks(head, number, circuit)
        if not local or local | circuit_marks(value) != {partial}:
            continue
        if (head['source'] != 'ocr' or head['block_index'] is None or '\n' in value.strip()
                or support_mentions(value) != {number}):
            return {}
        next_lines = [candidate for candidate in ocr[head['page']]
                      if _ocr_line_below(head.get('bbox_px'), candidate.get('bbox_px'))]
        if len(next_lines) != 1 or next_lines[0]['block_index'] != head['block_index'] + 1:
            return {}
        tail = next_lines[0]
        clauses = [value[m.end():].lstrip() for m in _EXPLICIT.finditer(value)
                   if not m['last'] and support_number(m['number']) == number
                   and re.search(r'\bот\s*$', value[:m.start()], re.I)]
        line = _CIRCUIT.match(clauses[0]) if len(clauses) == 1 else None
        if not line:
            return {}
        stub = clauses[0][line.end():].strip()
        if stub and not re.fullmatch(r'КТП\s*[-–]', stub, re.I):
            return {}
        tail_text = tail['text'].strip()
        pattern = (r'' if stub else r'КТП\s*[-–]?\s*')
        pattern += r'\d+(?:[/-]\d+)*\s*,\s*ориентировочной\b'
        if not re.match(pattern, tail_text, re.I) or '\n' in tail_text:
            return {}
        joined = value.rstrip() + ('' if stub else ' ') + tail_text
        if (support_mentions(joined) != {number}
                or support_circuit_marks(joined, number) | circuit_marks(joined) != {circuit}):
            return {}
        proven[ref] = tail['evidence_id']
    return proven


def _ocr_line_below(head, tail):
    if not head or not tail:
        return False
    height = min(head[3] - head[1], tail[3] - tail[1])
    width = min(head[2] - head[0], tail[2] - tail[0])
    overlap = min(head[2], tail[2]) - max(head[0], tail[0])
    dy = (tail[1] + tail[3] - head[1] - head[3]) / 2
    return width > 0 and height > 0 and overlap >= width / 2 and height / 2 <= dy <= 1.25 * height


def reviewed_route_supports(extracted, records, primary, bindings):
    """Admit explicitly traced plan labels, not labels merely near a line quote."""
    from .plan_verification import verify_plan_crop

    if not primary or not bindings:
        return {}
    pages = {p['page']: p for p in extracted['pages']}
    approved = defaultdict(list)
    for binding in bindings:
        if not isinstance(binding, dict) or binding.get('relation_type') != 'support_on_reviewed_route.v1':
            continue
        try:
            page = pages[binding['page']]
            if (binding['document_sha256'] != extracted['document']['sha256']
                    or binding['dpi'] != page['render']['dpi'] or binding['verification'] != 'visual_review'
                    or not isinstance(binding['reviewer'], str) or not binding['reviewer'].strip()):
                continue
            quote, = binding['evidence']
            # ВЛИ (0.4 kV) adds construction type; feeder and supply must still agree.
            name = re.sub(r'\s+от\s+(?=(?:СТП|КТП|ПС)\b)', ' ', quote['text'], flags=re.I)
            route = proven_circuit(circuit_marks(name))
            if not route:
                continue
            if route[:2] == ('0.4', 'вли') and primary[:2] == ('0.4', 'вл'):
                route = ('0.4', 'вл', *route[2:])
            refs = binding['label_evidence']
            if not isinstance(refs, dict) or not refs:
                continue
            labels = [records[ref] for ref in refs]
            if any(r['page'] != page['page'] or r['source'] not in {'visual_review', 'ocr'}
                   or refs[r['evidence_id']] != {'text': r['text'], 'bbox_px': r['bbox_px']}
                   or not support_number(r['text']) for r in labels):
                continue
            # OCR can only echo an explicitly verified visual label in the same box.
            visual = [r for r in labels if r['source'] == 'visual_review']
            if any(not any(support_number(v['text']) == support_number(r['text'])
                           and all(v['bbox_px'][i] <= r['bbox_px'][i] for i in (0, 1))
                           and all(v['bbox_px'][i] >= r['bbox_px'][i] for i in (2, 3)) for v in visual)
                   for r in labels if r['source'] == 'ocr'):
                continue
            if not verify_plan_crop(extracted, page, {**binding, 'evidence': [quote, *labels]}):
                continue
        except (KeyError, TypeError, ValueError, IndexError):
            continue
        for ref in refs:
            approved[ref].append((route, binding))
    # Competing or duplicate reviews never get first-record precedence.
    return {ref: matches[0][1] for ref, matches in approved.items()
            if len(matches) == 1 and matches[0][0] == primary}


def support_source_entity(digest, refs, number):
    """A source-local identity cannot be mistaken for a legacy circuit alias."""
    return f"support:{digest[:12]}:source:{min(refs)}:{number}"


def support_document_section(records, line_items):
    """Read a contiguous list of explicit support declarations under a named line.

    This local placement has no circuit key and cannot authorize legacy aliases.
    """
    by_block = {(r['page'], r['block_index']): r for r in records.values()
                if r['source'] == 'native_text'}
    scoped = {}
    for item in line_items:
        name = ' '.join(item['raw_value'].casefold().split())
        if not re.fullmatch(r'[\w -]+\s+линия', name):
            continue
        for ref in item['evidence_refs']:
            header = records[ref]
            if header['source'] != 'native_text' or ' '.join(header['text'].casefold().split()) != name:
                continue
            index = header['block_index'] + 1
            while entry := by_block.get((header['page'], index)):
                match = _EXPLICIT.match(re.sub(r'^\s*(?:существующая|проектируемая|новая)\s+', '',
                                               entry['text'].strip(), flags=re.I))
                if (not match or match['last'] or len(support_mentions(entry['text'])) != 1
                        or circuit_marks(entry['text']) or support_circuit_marks(entry['text'], match['number'])):
                    break
                scoped[entry['evidence_id']] = (ref, support_number(match['number']))
                index += 1
    return scoped


def engineering_parent_context(facts, review):
    """Shared, row-independent snapshot from preflight, before semantic mapping."""
    proofs = review.get('support_parent_proofs')
    entities = {e['entity_id']: (proofs or {}).get(e['entity_id'])
                for e in facts['entities'] if e['entity_type'] == 'support'
                and (proofs is None or e['entity_id'] in proofs
                     or e['entity_id'] in review.get('confirmed_support_sources', {}))}
    return {
        'known_entities': [{'entity_id': entity, 'kind': 'support',
                            'label': drawing_label(support_entity_identity(entity)['number'])}
                           for entity in sorted(entities) if support_entity_identity(entity)],
        'document_sha256': facts['document']['sha256'],
        'entity_lines': {entity: proof['line_id'] for entity, proof in entities.items() if proof},
        'line_marks': {proof['line_id']: [proof['circuit']] for proof in entities.values() if proof},
    }


def primary_line(marks):
    """A partial designation cannot override a sourced supply identifier."""
    complete = {mark for mark in marks if mark[-1]}
    remaining = complete | {mark for mark in marks if not mark[-1]
                            and not any(full[:4] == mark[:4] for full in complete)}
    return next(iter(remaining)) if len(remaining) == 1 else None


_DOCUMENT_PREFIX = re.compile(r'[0-9a-f]{6,64}', re.I)
_LOCAL_QUALIFIERS = frozenset({'local', 'plan', 'existing'})
# Astra decision: only an exactly existing entity or an explicit unambiguous
# legacy alias with a proven circuit scope is an acceptable parent.  A hash
# prefix alone never invents an entity, and a lone local number never
# identifies one, even when no second line was found.
PARENT_STATUSES = frozenset({'known', 'alias'})


def support_entity_identity(entity_id):
    """Parse a registered support entity id; ``None`` when it is not one.

    Identity is document-scoped and local-number based.  Excel placement is
    deliberately absent from the grammar: a row is not part of an identity.
    """
    if not isinstance(entity_id, str) or not entity_id.startswith('support:'):
        return None
    parts = entity_id.split(':')
    raw = parts[-1]
    if not raw or raw != raw.strip():
        return None
    number = support_number(raw)
    if number is None or number != raw:
        return None
    rest = parts[1:-1]
    if not rest:
        granularity, document, scope = 'document', None, None
    elif len(rest) == 1 and rest[0] in _LOCAL_QUALIFIERS:
        granularity, document, scope = rest[0], None, None
    elif len(rest) == 2 and rest[0] and _DOCUMENT_PREFIX.fullmatch(rest[0]) \
            and rest[1] in _LOCAL_QUALIFIERS:
        granularity, document, scope = rest[1], rest[0].lower(), None
    elif len(rest) >= 3 and rest[0] and _DOCUMENT_PREFIX.fullmatch(rest[0]) and rest[1] == 'semantic':
        granularity, document, scope = 'semantic', rest[0].lower(), ':'.join(rest[2:])
    elif len(rest) >= 3 and _DOCUMENT_PREFIX.fullmatch(rest[0]) and rest[1] == 'source':
        granularity, document, scope = 'source', rest[0].lower(), ':'.join(rest[2:])
    else:
        return None
    return {'entity_id': entity_id, 'document': document, 'granularity': granularity,
            'scope': scope, 'number': number}


class EngineeringParentIndex:
    """Explicit compatibility table between saved ids and current entities.

    Legacy ids (``support:7``, ``support:plan:7``, ``support:existing:7``) and
    the current ``support:<document>:local:7`` / ``...:semantic:<scope>:7``
    forms all denote one local identity.  A parent proposal is accepted when it
    is known, or when it is an explicit parseable alias of exactly one known
    entity whose circuit scope is positively proven by the proposal's own
    citations.  Nothing else is invented: a document hash prefix alone stays
    rejected, and a lone local number never identifies an entity even when the
    second line was never found.
    """

    def __init__(self, known_entities=(), document_sha256=None,
                 entity_lines=None, line_marks=None):
        self.document = document_sha256.lower() if isinstance(document_sha256, str) else None
        self.entity_lines = dict(entity_lines or {})
        self.line_marks = {line: frozenset(tuple(mark) for mark in (marks or ()) if len(mark) == 6 and all(mark))
                           for line, marks in (line_marks or {}).items()}
        self.known = {}
        self.by_number = defaultdict(set)
        for entry in known_entities or ():
            if not isinstance(entry, dict):
                continue
            entity_id = entry.get('entity_id')
            identity = support_entity_identity(entity_id)
            if identity is None or entry.get('kind') not in (None, 'support'):
                continue
            self.known[entity_id] = identity
            self.by_number[identity['number']].add(entity_id)
            label_number = support_number(entry.get('label')) if isinstance(entry.get('label'), str) else None
            if label_number:
                self.by_number[label_number].add(entity_id)

    def resolve(self, parent_id, cited_marks=frozenset()):
        marks = frozenset(cited_marks or ())
        if parent_id in self.known:
            circuit = self.line_marks.get(self.entity_lines.get(parent_id), frozenset())
            if marks and not any(all(agrees_with_circuit(mark, key) for mark in marks) for key in circuit):
                return {'proposed': parent_id, 'status': 'unproven', 'canonical': None,
                        'reason': 'cited_circuit_scope_does_not_prove_this_entity'}
            return {'proposed': parent_id, 'status': 'known', 'canonical': parent_id,
                    'reason': None}
        identity = support_entity_identity(parent_id)
        if identity is None:
            return {'proposed': parent_id, 'status': 'invalid', 'canonical': None,
                    'reason': 'not_a_support_entity_id'}
        if identity['document'] and self.document and identity['document'] != self.document[:len(identity['document'])]:
            return {'proposed': parent_id, 'status': 'foreign_document', 'canonical': None,
                    'reason': 'entity_belongs_to_another_document'}
        candidates = (sorted(self.by_number.get(identity['number'], ()))
                      if identity['document'] is None else [])
        if len(candidates) > 1:
            return {'proposed': parent_id, 'status': 'ambiguous', 'canonical': None,
                    'reason': 'several_known_entities_share_the_local_number'}
        if len(candidates) == 1:
            candidate = candidates[0]
            line = self.entity_lines.get(candidate)
            if (line is not None and marks
                    and proven_circuit(marks) in self.line_marks.get(line, frozenset())):
                return {'proposed': parent_id, 'status': 'alias', 'canonical': candidate,
                        'reason': 'same_local_number_proven_within_cited_circuit_scope'}
            return {'proposed': parent_id, 'status': 'unproven', 'canonical': None,
                    'reason': ('cited_circuit_scope_does_not_prove_this_entity' if marks
                               else 'local_number_alone_is_not_an_identity')}
        if self.document and identity['document'] \
                and self.document.startswith(identity['document']):
            # A well-formed document-scoped id is still an invention unless the
            # registry knows the entity; the hash prefix alone never accepts it.
            return {'proposed': parent_id, 'status': 'document_scoped', 'canonical': None,
                    'reason': 'identity_is_document_scoped_but_not_a_known_entity'}
        return {'proposed': parent_id, 'status': 'unknown', 'canonical': None,
                'reason': 'no_entity_with_this_identity_in_context'}



class LineEvidence:
    def __init__(self, records, primary):
        self.records = records
        self.primary = primary
        self.page_marks = defaultdict(set)
        self.page_refs = defaultdict(set)
        pages = defaultdict(list)
        for ref, record in records.items():
            pages[record['page']].append(record)
            marks = line_marks(record['text'])
            if marks:
                self.page_marks[record['page']].update(marks)
                self.page_refs[record['page']].add(ref)
        # OCR can split the feeder and its supply ID on the same baseline.
        for page, entries in pages.items():
            for left in entries:
                box = left.get('bbox_px')
                if not box or not re.search(r'\b(?:КТП|СТП|ПС)\s*[-–]?\s*$', left['text'], re.I):
                    continue
                right = [r for r in entries if r['source'] == left['source'] and r.get('bbox_px')
                         and 0 <= r['bbox_px'][0] - box[2] <= 3 * (box[3] - box[1])
                         and abs(r['bbox_px'][1] - box[1]) <= (box[3] - box[1]) / 2
                         and re.match(r'\s*\d', r['text'])]
                if len(right) == 1:
                    marks = line_marks(left['text'] + ' ' + right[0]['text'])
                    self.page_marks[page].update(marks)
                    self.page_refs[page].update((left['evidence_id'], right[0]['evidence_id']))
        self.known = set().union(*self.page_marks.values())

    def resolve(self, refs, *, page_context=False, alias=None):
        cited = [self.records[ref] for ref in refs]
        direct = set().union(*(line_marks(r['text']) for r in cited))
        pages = {r['page'] for r in cited}
        page = next(iter(pages)) if len(pages) == 1 else None
        local = self.page_marks[page]
        scope = primary_line(direct)
        proof = list(refs) if direct else []
        contextual = primary_line(local) if page_context else None
        if contextual and not direct and contextual != self.primary:
            # A page containing a reference to another circuit does not by itself
            # prove that an unlabelled field belongs to that other circuit.
            contextual = None
        if contextual and (not direct or all(mark == contextual or
                (not mark[-1] and mark[:4] == contextual[:4]) for mark in direct)):
            scope = contextual
            proof = sorted(set(refs) | self.page_refs[page])
        if not scope or (alias and scope[2:4] != alias):
            return 'unresolved', None, proof
        if not scope[-1] and any(mark[-1] and mark[:4] == scope[:4] for mark in self.known):
            return 'unresolved', None, proof
        if self.primary is None:
            return 'unresolved', None, proof
        if not self.primary[-1] and self.primary[:4] == scope[:4] and scope != self.primary:
            return 'unresolved', None, proof
        return ('same_line' if scope == self.primary else 'other_line'), scope, proof


class LineWriteGuard:
    """Block proven rival feeders without migrating the legacy Excel row plan."""

    def __init__(self, records, names):
        self.records = records
        named = set().union(*(line_marks(name) for name in names))
        self.primary = primary_line(named)
        complete = defaultdict(set)
        occurrences = defaultdict(set)
        for ref, record in records.items():
            for mark in line_marks(record['text']):
                if mark[-1]:
                    occurrences[mark].add(ref)
        # OCR of a place name can differ by one or more letters. A lone,
        # uncited spelling is not independent proof of another substation.
        # Explicit contradictions in a proposal's own citations still veto it.
        for mark, refs in occurrences.items():
            if (mark in named or mark[-1][0].isdigit() or len(refs) > 1
                    or any(records[ref]['source'] != 'ocr' for ref in refs)):
                complete[mark[:4]].add(mark)
        self.requires_proof = (bool(named) and self.primary is None) or any(
            len(marks) > 1 for key, marks in complete.items()
            if self.primary is None or key == self.primary[:4])

    def blocker(self, refs):
        """Return a diagnostic veto, not a positive authorization to write."""
        cited = set().union(*(line_marks(self.records[ref]['text']) for ref in refs))
        explicit = {mark for mark in cited if mark[-1]}
        if self.primary is not None and explicit - {self.primary}:
            if not self.primary[-1] and any(mark[:4] == self.primary[:4] for mark in explicit):
                return 'unresolved'
            return 'unresolved' if self.primary in explicit or len(explicit) > 1 else 'other_line'
        if self.requires_proof and (self.primary is None or explicit != {self.primary}
                                    or any(mark[:4] != self.primary[:4] for mark in cited)):
            return 'unresolved'
        return None
