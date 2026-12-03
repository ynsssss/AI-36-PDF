"""Require the original ruled PDF cells before publishing a ВОР quantity."""
from collections import defaultdict
import re
import pymupdf
from .project_document_facts import _vor_total, _vor_unit, _amount, _VOR_SECTION


_OPERATION = re.compile(
    r'^(?:монтаж|установка|присоединение|замер|повторное заземление|заземление|подвес|'
    r'измерение|испытание|проверка)\b', re.I)


def releasable_operation(name):
    """A row name that states its own operation, not equipment or prose."""
    return bool(_OPERATION.match(name or '')) and not re.search(r'[ģ\ufffd]', name or '')


def norm(s):
    return ' '.join((s or '').split()).casefold()


def _name_key(text):
    """Compare a work name without the list marker used in drawn tables."""
    return re.sub(r'^[-–—•·]\s*', '', norm(text))


def verified_work_rows(pdf, facts):
    ordinary = [f for f in facts if f['role'] != 'work.table_quantity']
    candidates = defaultdict(list)
    for f in facts:
        if f['role'] == 'work.table_quantity':
            candidates[int(f['proof']['header_ref'].split(':')[0][1:])].append(f)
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
                # Restrict the first release to self-contained named operations; variants
                # introduced by a subtotal, damaged marks and compound measures stay in review.
                if not releasable_operation(f['field']): continue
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
