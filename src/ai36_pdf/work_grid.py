"""Require the original ruled PDF cells before publishing a ВОР quantity."""
from collections import defaultdict
import re
import pymupdf
from .project_document_facts import _vor_unit, _amount, _VOR_SECTION


def norm(s):
    return ' '.join((s or '').split()).casefold()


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
                    if not section or not pos.isdecimal() or not name or not unit or not qty: continue
                    # Continuation-only rows qualify the work. Do not publish a truncated caption.
                    if i+1 < len(rows):
                        following = [norm(s) for s in rows[i+1]]
                        if following[cols[1]] and not any(following[c] for c in (cols[0],cols[2],cols[3])) and not _VOR_SECTION.fullmatch(following[cols[1]]): continue
                    boxes = [table.rows[i].cells[c] for c in cols[:4]]
                    if all(boxes): cells.append((section,int(pos),name,_vor_unit(unit),_amount(qty),boxes))
            for f in group:
                pr = f['proof']; box = pymupdf.Rect(pr['row_box'])
                # Restrict the first release to self-contained named operations; variants
                # introduced by a subtotal, damaged marks and compound measures stay in review.
                if not re.match(r'^(?:монтаж|установка|присоединение|замер|повторное заземление|заземление|подвес)\b',f['field'],re.I) or re.search(r'[ģ\ufffd]', f['field']): continue
                hits = [bs for sec,n,name,u,q,bs in cells if sec==norm(pr['section']) and n==pr['position'] and name==norm(f['field']) and u==f['unit'] and q==f['value'] and all(box.intersects(pymupdf.Rect(b)) for b in bs)]
                if len(hits)==1:
                    pr['drawn_cell_boxes'] = hits[0]
                    ordinary.append(f)
    return ordinary
