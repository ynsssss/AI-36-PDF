"""Source-bound role proof for the main-line conductor mark."""
from __future__ import annotations

import copy
import re

from .support_identity import line_marks


TYPE_MATERIAL_SCOPES = frozenset({'support_type', 'support_category', 'type_reference'})
CONDUCTOR_FIELD = 'conductor.mark'
EXCLUSION_REASON = 'all_cited_evidence_is_type_material_table_row'
DESCENT_EXCLUSION_REASON = 'all_cited_evidence_is_descent_wire_row'
UNPROVEN_REASON = 'main_conductor_role_unproven'
LINE_IDENTITY_PREFIX = 'line_identity_'
POLICY = ('require the whole designation in a line-construction clause, aligned '
          'line-installation work row or explicit primary-feeder label; '
          'withhold type, descent and mixed-scope evidence')
DESCENT_POLICY = ('exclude a conductor.mark proposal only when every cited record belongs to a '
                  'source-bound logical row describing a descent/branch wire and the row mark '
                  'equals the proposal as a whole token')

NON_MAIN_WIRE = re.compile(
    r'\b(?:спуск\w*|ввод\w*|ответвлени\w*)\b|\b(?:к|до)\s+(?:щит\w*|ВЩУ|ШУ)(?!\w)', re.I)

_LINE = r'в\s*/?\s*л(?:и)?\s*[-–]?\s*\d+(?:[.,]\d+)?\s*к\s*в\b'
_FEEDER_LABEL = (rf'{_LINE}\s*[лф]\s*[.\-–]?\s*\d+\s+'
                 r'(?:ктп|стп|пс)\s*[-–]?\s*№?\s*\d+(?:[/-]\d+)*')
_BUILD = rf'\bстроительств\w*\s+(?:участка\s+)?{_LINE}'
_WIRE = r'прово[дб]'
_WORK_HEADING = re.compile(rf'(?:монтажные работы|ве[дб]омость объемов работ)\s+{_LINE}')
_CLAUSE = re.compile(r'[;§]|[.!?](?=\s|$)|\n\s*\d+\.\s')


def _normalize(value):
    return ' '.join(str(value or '').split()).casefold()


def _is_type_material_row(row, designation):
    return (row.get('evidence_source') == 'native_text'
            and row.get('item_kind') == 'specification_row'
            and row.get('scope') in TYPE_MATERIAL_SCOPES
            and bool(_normalize(row.get('mark_raw')))
            and _normalize(row.get('mark_raw')) == designation)


def _is_descent_wire_row(row, designation):
    """A specification/work row for a descent or branch wire, never the main run."""
    return (row.get('status') in (None, 'readable')
            and _normalize(row.get('mark_raw'))
            and _normalize(row.get('mark_raw')) == designation
            and bool(NON_MAIN_WIRE.search(str(row.get('description_raw') or ''))))


def _rows_for_any_record(record, logical_rows):
    """Rows owning this record for either text source (native or OCR)."""
    source = record.get('source')
    index = record.get('block_index')
    key = {'native_text': 'native_block_indices', 'ocr': 'block_indices',
           'visual_review': 'block_indices'}.get(source)
    if key is None or index is None:
        return []
    return [row for row in logical_rows
            if row.get('page') == record.get('page')
            and row.get('evidence_source') == source
            and index in (row.get(key) or ())]


def _row_audit(row):
    return {'page': row.get('page'), 'scope': row.get('scope'),
            'item_kind': row.get('item_kind'), 'mark_raw': row.get('mark_raw'),
            'native_block_indices': list(row.get('native_block_indices') or [])}


def _evidence_audit(record, rows):
    return {'evidence_id': record.get('evidence_id'), 'page': record.get('page'),
            'source': record.get('source'), 'block_index': record.get('block_index'),
            'text': record.get('text'), 'bbox_px': copy.deepcopy(record.get('bbox_px')),
            'logical_rows': [_row_audit(row) for row in rows]}


def _scope_evidence(refs, records, logical_rows, designation, predicate):
    """Return (authorised, evidence) when every cited record is owned only by qualifying rows."""
    evidence, authorised = [], bool(designation and refs)
    for ref in refs:
        record = records.get(ref)
        if record is None:
            return False, evidence
        rows = _rows_for_any_record(record, logical_rows)
        evidence.append(_evidence_audit(record, rows))
        if not rows or any(not predicate(row, designation) for row in rows):
            authorised = False
    return authorised, evidence


def descent_wire_evidence(refs, records, logical_rows, raw_value):
    """True when a mark quotation belongs only to descent/branch-wire rows."""
    authorised, evidence = _scope_evidence(refs, records, logical_rows,
                                           _normalize(raw_value), _is_descent_wire_row)
    return authorised, evidence


def _clause_proves_mark(text, token):
    def proves(clause):
        if NON_MAIN_WIRE.search(clause):
            return False
        # The mark must immediately follow a wire-role phrase or be the first
        # token in the construction length's parenthetical specification.
        return bool(re.search(rf'{_BUILD}.{{0,240}}?(?:\b{_WIRE}ом\s+(?:марки\s+)?|'
                              rf'\bпротяж[её]н\w*\s+\d+[.,]?\d*\s*к?м\s*\()'
                              rf'[\s:(«]*{token}', clause)
                    or re.match(rf'^(?:марка\s+{_WIRE}а|{_WIRE})\s+'
                                rf'(?:для\s+)?(?:участка\s+)?{_LINE}\s*[:–-]\s*{token}', clause))

    return any(proves(_normalize(part.replace('_', ' '))) for part in _CLAUSE.split(text))


def _ocr_prefix(record, records):
    """Walk adjacent lines of one OCR text column, never a page-wide text join."""
    prefix = []
    current = record
    for _ in range(3):
        box = current.get('bbox_px')
        if not box:
            break
        x0, y0, x1, y1 = box
        h = y1 - y0
        predecessors = []
        for other in records.values():
            if other['page'] != record['page'] or other['source'] != 'ocr' or not other.get('bbox_px'):
                continue
            a, b, c, d = other['bbox_px']
            if (b < y0 and -0.15 * h <= y0 - d <= 0.6 * h
                    and 0.5 * h <= d - b <= 1.75 * h
                    and min(x1, c) - max(x0, a) >= 0.7 * min(x1 - x0, c - a)):
                predecessors.append(other)
        if len(predecessors) != 1:
            break
        current = predecessors[0]
        prefix.insert(0, current)
    return prefix


def _work_row_heading(record, rows, records, token):
    for row in rows:
        description = _normalize(row.get('description_raw'))
        if not (row.get('status') == 'readable' and row.get('scope') == 'project_total'
                and row.get('item_kind') == 'work_row' and row.get('bbox_px')
                and not NON_MAIN_WIRE.search(description)
                and re.match(rf'^монтаж\s+{_WIRE}а\s+{token}', description)):
            continue
        header_indices = set(row.get('header_block_indices') or ())
        page_records = [r for r in records.values() if r['page'] == record['page']
                        and r['source'] == record['source'] and r.get('bbox_px')]
        header_bottom = max((r['bbox_px'][3] for r in page_records
                             if r['block_index'] in header_indices), default=None)
        if header_bottom is None:
            continue
        x0, y0, x1, _ = row['bbox_px']
        headings = [r for r in page_records
                    if x0 <= r['bbox_px'][0] < r['bbox_px'][2] <= x1
                    and header_bottom <= r['bbox_px'][1] < r['bbox_px'][3] <= y0
                    and _WORK_HEADING.fullmatch(_normalize(r['text']))]
        if len(headings) == 1:
            return headings[0]
    return None


_PROJECT_LABEL = re.compile(r'проектир(?:\.|уемая)\s+(вл[з3]?\s*[-–]?\s*\d+(?:[.,]\d+)?'
                            r'\s*к[вb]\s*[лф]\.?\s*\d+\s+(?:пс|ктп|стп)\s*[-–]?\s*'
                            r'(?:[а-яё]+(?:-\d+)?|\d+(?:[/-]\d+)*))')
_PLAN_LENGTH = r'\s*,?\s*l\s*=\s*\d+[.,]\d+\s*[кk][мm]\.?'
_GROUPED_MARK = re.compile(r'сип\s*-\s*\d+\s+[2-9]\d*\s*[xх×*]\s*\(\s*1\s*[xх×*]\s*[1-9]\d*(?:[.,]\d+)?\s*\)')
_DEMOLITION = re.compile(r'демонтаж\s+сип\s*-\s*\d+\s+[\d.,xх×*()+ ]+' + _PLAN_LENGTH)


def _paired_leaders(page, boxes):
    """Recognize only the paired shelf dialect: project above, demolition below.

    Work in rotated PDF points (OCR axes), not PDF content-stream coordinates.
    A crossing along a leader does not count: its *far endpoint* must land.
    """
    from math import dist

    mark, removal = boxes
    height = mark[3] - mark[1]
    if height <= 0:
        return None
    tol = 1.0  # PDF points: accommodate CAD stroke joins, not OCR proximity
    black, blue = (0, 0, 0), (0, 0, 1)
    edges = [(i, p['color'], tuple(a * page.rotation_matrix), tuple(b * page.rotation_matrix))
             for i, p in enumerate(page.get_drawings()) if p.get('color') in (black, blue)
             for kind, a, b, *rest in p['items'] if kind == 'l' and not rest
             and dist(a, b) > height]
    shelves = [(i, a, b) for i, color, p, q in edges if color == black
               for a, b in [sorted((p, q))] if abs(a[1] - b[1]) <= tol
               and abs(a[0] - mark[0]) <= height / 2 and b[0] >= mark[2] - tol
               and mark[3] - tol <= a[1] <= removal[1] + tol]
    if len(shelves) != 1:
        return None
    shelf_id, joint, _ = shelves[0]
    branches = [(i, b) for i, color, p, q in edges if color == black and i != shelf_id
                for a, b in [(p, q), (q, p)] if dist(a, joint) <= tol
                and b[0] < joint[0] and b[1] > removal[3]]
    if len(branches) != 2 or len({i for i, _ in branches}) != 2:
        return None
    callout_paths = {shelf_id, *(i for i, _ in branches)}

    def contacts(point, color):
        matches = {}
        for i, rgb, a, b in edges:
            if rgb != color or i in callout_paths:
                continue
            dx, dy = b[0] - a[0], b[1] - a[1]
            t = ((point[0] - a[0]) * dx + (point[1] - a[1]) * dy) / (dx*dx + dy*dy)
            if 0 < t < 1 and dist(point, (a[0] + t*dx, a[1] + t*dy)) <= tol:
                matches[i] = (a, b)
        return matches

    project, demolition = [], []
    for i, tip in branches:
        colored, plain = contacts(tip, blue), contacts(tip, black)
        if len(colored) == 1 and not plain:
            span_id, ends = next(iter(colored.items()))
            connected = {j for j, rgb, a, b in edges if rgb == blue and j != span_id
                         and any(dist(e, p) <= tol for e in ends for p in (a, b))}
            if connected:
                project.append((i, tip, span_id, sorted(connected)))
        if len(plain) == 1 and not colored:
            demolition.append((i, tip, next(iter(plain))))
    if len(project) != 1 or len(demolition) != 1:
        return None
    pi, pt, span, connected = project[0]
    di, dt, retired = demolition[0]
    if pt[1] >= dt[1]:  # order of tips must agree with the two text rows
        return None
    selected = {shelf_id, pi, di, span, retired, *connected}
    return {'shelf_path': shelf_id, 'project_leader': pi, 'project_tip_pt': pt,
            'project_span': span, 'connected_spans': connected, 'demolition_leader': di,
            'demolition_tip_pt': dt, 'demolition_span': retired,
            'segments_rotated_pdf_pt': [(i, a, b) for i, _, a, b in edges if i in selected]}


def _projected_callout(record, records, guard, token, extracted):
    if (not extracted or record['source'] != 'ocr' or not guard.primary or not guard.primary[-1]
            or not record.get('bbox_px') or not re.fullmatch(token + _PLAN_LENGTH, _normalize(record['text']))):
        return None
    x0, y0, x1, y1 = record['bbox_px']
    h = y1 - y0
    aligned = [r for r in records.values() if r is not record and r['page'] == record['page']
               and r['source'] == 'ocr' and r.get('bbox_px') and abs(r['bbox_px'][0] - x0) <= h/2
               and min(x1, r['bbox_px'][2]) - x0 >= (x1 - x0)/2]
    headings = [(r, m[1]) for r in aligned if -h/4 <= y0 - r['bbox_px'][3] <= h/2
                and (m := _PROJECT_LABEL.fullmatch(_normalize(r['text'])))]
    removals = [r for r in aligned if -h/4 <= r['bbox_px'][1] - y1 <= h/2
                and _DEMOLITION.fullmatch(_normalize(r['text']))]
    if len(headings) != 1 or len(removals) != 1:
        return None
    heading, label = headings[0]
    # The protected-wire class ВЛЗ (OCR: ВЛ3) is a variant of ВЛ for this
    # reconstruction callout only; retain exact voltage, feeder and supply.
    identity = line_marks(re.sub(r'^вл[з3]', 'вл', label))
    primary = guard.primary
    primary = (primary[0], 'вл' if primary[1] == 'влз' else primary[1], *primary[2:])
    if identity != {primary}:
        return None
    removal = removals[0]
    page_no = record['page']
    render = next((p.get('render') for p in extracted['pages'] if p['page'] == page_no), None)
    dpi = render and render.get('dpi')
    if not dpi or dpi <= 0:
        return None
    try:
        from hashlib import sha256
        from pathlib import Path
        import pymupdf

        document = extracted['document']
        from .source_locator import source_path
        data = Path(source_path(document)).read_bytes()
        digest = sha256(data).hexdigest()
        if digest != document['sha256']:
            return None
        with pymupdf.open(stream=data, filetype='pdf') as pdf:
            geometry = _paired_leaders(pdf[page_no - 1], [
                tuple(v * 72 / dpi for v in r['bbox_px']) for r in (record, removal)])
    except (ImportError, OSError, IndexError, ValueError, RuntimeError):
        return None
    if geometry:
        return ('projected_conductor_vector_callout', [heading, record, removal],
                {**geometry, 'document_sha256': digest, 'page': page_no, 'ocr_dpi': dpi})
    return None


def main_conductor_admission(item, records, logical_rows, guard, *, extracted=None):
    """Return (blocker, literal citation audit, positive role proof).

    Used before either path can create a main-line fact. Correction metadata,
    model rationale and a collision-free line registry are not role evidence.
    """
    designation = _normalize(item.get('normalized_value', item.get('raw_value')))
    refs = item.get('evidence_refs') or []
    for predicate, reason in ((_is_type_material_row, EXCLUSION_REASON),
                              (_is_descent_wire_row, DESCENT_EXCLUSION_REASON)):
        matches, evidence = _scope_evidence(refs, records, logical_rows, designation, predicate)
        if matches:
            return reason, evidence, None
    if not designation or not refs or any(ref not in records for ref in refs):
        return UNPROVEN_REASON, evidence, None
    if scope := guard.blocker(refs):
        return LINE_IDENTITY_PREFIX + scope, evidence, None
    token = rf'(?<!\w){re.escape(designation)}(?!\w|\s*[/+×*\-]|[.,]\d)'
    proof = plan = None
    for ref in refs:
        record = records[ref]
        rows = _rows_for_any_record(record, logical_rows)
        if any((row.get('scope') in TYPE_MATERIAL_SCOPES
                and _normalize(row.get('mark_raw')) == designation)
               or _is_descent_wire_row(row, designation)
               for row in rows):
            return UNPROVEN_REASON, evidence, None
        # Do not bind the designation by borrowing it from an uncited block.
        if not re.search(token, _normalize(record['text'])):
            continue
        if any(re.search(token, _normalize(part)) and NON_MAIN_WIRE.search(part)
               for part in _CLAUSE.split(record['text'])):
            return UNPROVEN_REASON, evidence, None
        if heading := _work_row_heading(record, rows, records, token):
            proof = ('line_installation_work_row', [heading, record])
        if rows:
            continue
        if (_GROUPED_MARK.fullmatch(designation) and
                (candidate := _projected_callout(record, records, guard, token, extracted))):
            plan = candidate
        # A standalone native label ties the whole mark directly to the full
        # primary feeder. A shared page, another block or a partial ID cannot.
        if (record['source'] == 'native_text' and guard.primary and guard.primary[-1]
                and len(record['text'].strip().splitlines()) == 1
                and re.fullmatch(rf'{token}\s+{_FEEDER_LABEL}', _normalize(record['text']))
                and line_marks(record['text']) == {guard.primary}):
            proof = ('primary_feeder_label', [record])
        prefix = _ocr_prefix(record, records) if record['source'] == 'ocr' else []
        for i in range(len(prefix), -1, -1):
            context = [*prefix[i:], record]
            if (_clause_proves_mark('\n'.join(r['text'] for r in context), token)
                    and not guard.blocker([*refs, *(r['evidence_id'] for r in context)])):
                proof = ('line_construction_clause', context)
                break
    if plan:
        role, sources, geometry = plan
        return None, evidence, {'role': role, 'geometry': geometry, 'sources': [
            _evidence_audit(r, _rows_for_any_record(r, logical_rows)) for r in sources]}
    if proof is None:
        return UNPROVEN_REASON, evidence, None
    role, sources = proof
    return None, evidence, {'role': role, 'sources': [
        _evidence_audit(r, _rows_for_any_record(r, logical_rows)) for r in sources]}


def review_conductor_scope(proposals, records, logical_rows, guard):
    kept, excluded, admitted = [], [], []
    for item, correction in proposals:
        if item.get('field_key') != CONDUCTOR_FIELD:
            kept.append((item, correction))
            continue
        reason, evidence, proof = main_conductor_admission(item, records, logical_rows, guard)
        audit = {'field_key': CONDUCTOR_FIELD, 'item': copy.deepcopy(item), 'evidence': evidence}
        if correction is not None:
            audit['correction'] = copy.deepcopy(correction)
        if reason:
            audit['reason'] = reason
            if reason.startswith(LINE_IDENTITY_PREFIX):
                audit['line_scope'] = reason.removeprefix(LINE_IDENTITY_PREFIX)
            excluded.append(audit)
        else:
            kept.append((item, correction))
            admitted.append({**audit, 'role_proof': proof})
    return kept, excluded, admitted
