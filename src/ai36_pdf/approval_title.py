"""Read a project title from the labelled name band of a native approval sheet."""
from pathlib import Path
import hashlib
import re

from .contracts import Candidate, Provenance
from .source_locator import source_path


def name_band(lines):
    """PDF lines are (text, bbox in pt); adjacent code must not enter the title."""
    def only(pattern):
        hits = [(text, box) for text, box in lines if re.fullmatch(pattern, text.strip(), re.I)]
        return hits[0][1] if len(hits) == 1 else None
    heading = only(r'согласования проектно-рабочей документации на объект')
    name = only(r'наименование\s*:')
    code = only(r'шифр ПД\s*:')
    if not (heading and name and code and heading[3] < name[1] < code[1]
            and abs(name[0]-code[0]) < 5 and 0 <= code[1]-name[3] < 12):
        return []
    if any(t.strip() and b[0] >= name[2] and b[1] < name[3]-1 < b[3]-2
           for t,b in lines):
        return []  # A value line crosses the boundary: never admit its prefix.
    rows = sorted(((t.strip(), b) for t, b in lines if t.strip() and b[0] >= name[2]
                   and b[1] >= heading[3]-1 and b[3] <= name[3]+1), key=lambda x: x[1][1])
    # Unique stacked value, anchored on the name label, with a contract prefix.
    if not rows or abs(rows[-1][1][3]-name[3]) > 4 or not re.match(r'^\d{4}/[^\s,]+,\s*\S', rows[0][0]):
        return []
    for (_, prev), (_, cur) in zip(rows, rows[1:]):
        if not (-2 <= cur[1]-prev[3] <= 5):
            return []
    return rows


def approval_title(extracted, records):
    native = [r for r in records.values() if r.get('source') == 'native_text']
    pages = {r['page'] for r in native if 'согласования проектно-рабочей документации на объект' in r['text'].casefold()}
    if len(pages) != 1:
        return None
    page, = pages
    path = Path(source_path(extracted['document']) or '')
    if not path.is_file():
        return None
    data = path.read_bytes(); digest = extracted['document']['sha256']
    if hashlib.sha256(data).hexdigest() != digest:
        return None
    import pymupdf
    with pymupdf.open(stream=data,filetype='pdf') as pdf:
        if not 1 <= page <= len(pdf):
            return None
        lines = [(''.join(s['text'] for s in line['spans']), line['bbox']) for block in pdf[page-1].get_text('dict')['blocks'] for line in block.get('lines', [])]
    rows = name_band(lines)
    if not rows:
        return None
    dpi = next(p['render']['dpi'] for p in extracted['pages'] if p['page']==page)
    proof = []
    for literal, box in rows:
        px = tuple(v*dpi/72 for v in box)
        cx,cy = (px[0]+px[2])/2,(px[1]+px[3])/2
        hits = [r for r in native if r['page']==page and literal in [t.strip() for t in r['text'].splitlines()] and r.get('bbox_px') and r['bbox_px'][0]<=cx<=r['bbox_px'][2] and r['bbox_px'][1]<=cy<=r['bbox_px'][3]]
        if len(hits) != 1:
            return None
        proof.append(Provenance(digest,page,px,'direct_text','PyMuPDF',{'rule_id':'native.approval_name_band.v1','evidence_id':hits[0]['evidence_id'],'literal_line':literal},dpi))
    raw = '\n'.join(t for t,_ in rows)
    return Candidate(raw,' '.join(raw.split()),None,'project_full_title','document_text',tuple(proof),None,None)
