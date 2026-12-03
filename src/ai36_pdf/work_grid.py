"""Require the original ruled PDF cells before publishing a ВОР quantity."""
from collections import defaultdict
import re
import pymupdf
from .project_document_facts import (
    _vor_total, _vor_unit, _amount, _VOR_SECTION, releasable_row)


def norm(s):
    return ' '.join((s or '').split()).casefold()


def _name_key(text):
    """Compare a work name without the list marker used in drawn tables."""
    return re.sub(r'^[-–—•·]\s*', '', norm(text))


def _scan_verified(fact, by_table):
    """Re-check a scanned row against the same drawn grid before release."""
    from .project_document_facts import (
        _amount, _scan_cell_text, _scan_columns, _scan_section, _scan_unit,
        _vor_total, _SCAN_ALIAS_CONFIDENCE, _SCAN_CELL_CONFIDENCE,
        _SCAN_CONTINUATION_CONFIDENCE, _SCAN_NAME_CONFIDENCE,
        _SCAN_POSITION_CONFIDENCE, _SCAN_UNIT_ALIASES,
    )

    proof = fact.get('proof') or {}
    form = by_table.get(proof.get('table_id'))
    if form is None or form.source != 'raster':
        return False
    if fact.get('value') != proof.get('value') or fact.get('unit') != proof.get('unit'):
        return False
    columns = _scan_columns(form)
    if columns is None:
        return False
    row_index = proof.get('row')
    if not isinstance(row_index, int) or not 1 <= row_index <= len(form.rows):
        return False
    row = form.rows[row_index - 1]
    expected = {'pos': proof.get('position_text'), 'unit': proof.get('unit_text'),
                'qty': proof.get('qty_text')}
    minima = {'pos': _SCAN_POSITION_CONFIDENCE, 'name': _SCAN_NAME_CONFIDENCE,
              'unit': _SCAN_CELL_CONFIDENCE, 'qty': _SCAN_CELL_CONFIDENCE}
    for role, minimum in minima.items():
        cell = row[columns[role]] if columns[role] < len(row) else None
        if not cell or cell.get('conf') is None or cell['conf'] < minimum:
            return False
        if role in expected and norm(_scan_cell_text(row, columns[role])) != norm(expected[role]):
            return False
    merged = norm(_scan_cell_text(row, columns['name']))
    for item in proof.get('continuations') or ():
        if not isinstance(item, (list, tuple)) or len(item) != 3:
            return False
        row_number, column, text = item
        if column != columns['name'] or not 1 <= row_number <= len(form.rows):
            return False
        following = form.rows[row_number - 1]
        cell = following[column] if column < len(following) else None
        if not cell or (cell.get('conf') or 0) < _SCAN_CONTINUATION_CONFIDENCE:
            return False
        if norm(cell['text']) != norm(text):
            return False
        merged = norm(merged + ' ' + cell['text'])
    if merged != norm(proof.get('name')):
        return False
    unit = _scan_unit(proof.get('unit_text'))
    if not unit or unit != proof.get('unit'):
        return False
    token = (proof.get('unit_text') or '').casefold().replace(' ', '')
    if (token in _SCAN_UNIT_ALIASES
            and (row[columns['unit']].get('conf') or 0) < _SCAN_ALIAS_CONFIDENCE):
        return False
    name = proof.get('name') or ''
    if not releasable_row(proof.get('section'), name) or _vor_total(name):
        return False
    if not _scan_section(proof.get('section') or ''):
        return False
    if _amount(proof.get('qty_text'), integer=(unit == 'шт')) != proof.get('value'):
        return False
    refs = {form.cell_ref(row_index, columns[role])
            for role in ('pos', 'name', 'unit', 'qty')}
    if not refs.issubset(set(proof.get('row_refs') or ())):
        return False
    boxes = [row[columns[role]]['box'] for role in ('pos', 'name', 'unit', 'qty')]
    if len(boxes) != 4 or any(len(box) != 4 for box in boxes):
        return False
    proof['drawn_cell_boxes'] = boxes
    return True


def verified_work_rows(pdf, facts, forms=None):
    ordinary = [f for f in facts if f['role'] != 'work.table_quantity']
    candidates = defaultdict(list)
    scanned = []
    for f in facts:
        if f['role'] != 'work.table_quantity':
            continue
        if (f.get('proof') or {}).get('source') == 'raster':
            scanned.append(f)
        else:
            candidates[int(f['proof']['header_ref'].split(':')[0][1:])].append(f)
    if scanned and forms is not None:
        by_table = {form.table_id: form for form in forms}
        for fact in scanned:
            if _scan_verified(fact, by_table):
                ordinary.append(fact)
    with pymupdf.open(pdf) as original:
        for page, group in candidates.items():
            cells = []
            for table in original[page-1].find_tables().tables:
                cols = None
                section = ''
                rows = table.extract()
                for i, line in enumerate(rows):
                    vals = [norm(s) for s in line]
                    headers = ('№ п/п','наименование','ед. изм.','количество','примечания')
                    if all(vals.count(h)==1 for h in headers):
                        cols = [vals.index(h) for h in headers]; section = ''; continue
                    if not cols: continue
                    pos, name, unit, qty, note = (vals[c] for c in cols)
                    if _VOR_SECTION.fullmatch(name) and not pos:
                        section = name; continue
                    if not pos.isdecimal() or not name or not unit or not qty: continue
                    # A name-only row directly below continues the caption.
                    # Merge it instead of publishing or dropping a truncated name.
                    j = i + 1
                    while j < len(rows):
                        following = [norm(s) for s in rows[j]]
                        if (following[cols[1]]
                                and not any(following[c] for c in (cols[0],cols[2],cols[3]))
                                and not _VOR_SECTION.fullmatch(following[cols[1]])
                                and not _vor_total(following[cols[1]])):
                            name = name + ' ' + following[cols[1]]
                            j += 1
                            continue
                        break
                    boxes = [table.rows[i].cells[c] for c in cols[:4]]
                    if all(boxes): cells.append((section,int(pos),name,_vor_unit(unit),_amount(qty),boxes))
            for f in group:
                pr = f['proof']; box = pymupdf.Rect(pr['row_box'])
                # Release named operations, or equipment rows of a commissioning
                # section; subtotals, damaged marks and compound measures stay in review.
                if not releasable_row(pr.get('section'), f['field']): continue
                want = norm(pr['section'])
                hits = [bs for sec,n,name,u,q,bs in cells
                        if (sec == want or (not sec and (pr.get('section_from_title')
                                                         or pr.get('scope_from_leading'))))
                        and n==pr['position'] and _name_key(name)==_name_key(f['field'])
                        and u==f['unit'] and q==f['value']
                        and all(box.intersects(pymupdf.Rect(b)) for b in bs)]
                if len(hits)==1:
                    pr['drawn_cell_boxes'] = hits[0]
                    ordinary.append(f)
    return ordinary
