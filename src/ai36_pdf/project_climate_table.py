"""Identify the numbered characteristics table, not an electrical circuit."""
from collections import defaultdict
import re

_ASSIGNMENT = 'задание на проектирование'
_HEADERS = ('наименование характеристики', 'показатель характеристики')
_ID = re.compile(r'[0-9]{4}/[А-ЯЁ]+/[А-ЯЁ]?[0-9]+')


def _rows(table, records, scale):
    # Only consecutive, equally divided two-column rows can carry the heading.
    for row in table.rows:
        cells = sorted(c for c in row.cells if c is not None)
        if len(cells)!=2 or cells[0][2]!=cells[1][0] or cells[0][1::2]!=cells[1][1::2]:
            yield None, [], []
            continue
        values = []
        for cell in cells:
            x,y,r,b = (v*scale for v in cell)
            hits = []
            for rec in records:
                l,t,h,k = rec['box']
                if l < r and h > x and t < b and k > y:
                    # A block crossing the divider isn't evidence in either cell.
                    if l < x or h > r or t < y or k > b:
                        hits = []
                        break
                    hits.append(rec)
            values.append(hits)
        yield (cells[0][0],cells[0][2],cells[1][2]), *values


def numbered_climate_tables(pdf, document, index):
    import pymupdf

    by_page = defaultdict(list)
    for rec in index.values():
        if rec.get('box') and rec.get('method') in ('ocr','native_text'):
            by_page[rec['page']].append(rec)
    scopes = defaultdict(list)
    with pymupdf.open(pdf) as source:
        for item in document['pages']:
            n = item['page']
            records = by_page.get(n, ())
            if not (any('климатических условий по' in r['text'].casefold() for r in records)
                    and any(r['text'].strip().casefold()==_ASSIGNMENT for r in records)):
                continue
            page = source[n-1]
            methods = {r['method'] for r in records}
            dpi = (item.get('render') or {}).get('dpi')
            if page.rotation or len(methods)!=1:
                continue
            scale = 1.0
            if 'ocr' in methods:
                if not dpi or dpi <= 0:
                    continue
                scale = dpi/72
            for table in page.find_tables().tables:
                header = assignment = columns = None
                for cols, left, right in _rows(table, records, scale):
                    first = left[0]['text'].strip().casefold().rstrip(',.') if len(left)==1 else ''
                    second = right[0]['text'].strip() if len(right)==1 else ''
                    if cols != columns or cols is None:
                        header = assignment = None
                    columns = cols
                    if (first,second.casefold().rstrip(',.'))==_HEADERS:
                        header, assignment = [left[0]['ref'],right[0]['ref']], None
                    elif any(_ASSIGNMENT in r['text'].casefold() for r in left):
                        assignment = None
                        if header and first==_ASSIGNMENT and _ID.fullmatch(second):
                            assignment = (second, (*header,left[0]['ref'],right[0]['ref']))
                    elif assignment and len(right)==1 and re.fullmatch(r'[1-9]\s*/\s*[1-9]',second):
                        key = frozenset(r['ref'] for r in [*left,*right])
                        scopes[key].append(assignment)
    return {k:v[0] for k,v in scopes.items() if len(v)==1}
