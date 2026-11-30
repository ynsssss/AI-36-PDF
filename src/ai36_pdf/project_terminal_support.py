"""Identify an individual LV support on a native CAD plan, without a nearest-label match.

Narrow convention: one named wire callout, its leader on a continuous power
polyline, a symbol at an endpoint or unbranched bend, and a numbered leader
ending at its centre.
The support mark and construction must agree with the drawing's own schedule.
PDF points in the receipt are drawing geometry, never asset coordinates.
"""
import re

from .project_wire_extent import _CAPTION, _captions, _flat, _key, _page_blocks

_SHEET = 'ВЛ-0,4кВ'
_LABEL = re.compile(r'([1-9]\d*)\n([А-ЯЁ]+\d+[А-ЯЁ0-9*-]*)(?:\nОПН-0[.,]4кВ)?', re.I)
_GROUP = re.compile(r'Одноцепные ВЛИ-0[.,]4кВ', re.I)


def _one(seq):
    values = list(seq)
    return values[0] if len(values) == 1 else None


def _segments(path):
    items = path['items']
    if (path['type'] != 's' or path['closePath'] or path['stroke_opacity'] != 1 or not items
            or any(item[0] != 'l' for item in items)
            or any(a[2] != b[1] for a,b in zip(items, items[1:]))):
        return []
    return items


def _dot(a,b):
    return a[0]*b[0] + a[1]*b[1]


def _on(point, start, end, tolerance):
    delta = end-start
    if abs(delta) == 0:
        return False
    t = _dot(point-start,delta)/_dot(delta,delta)
    return 0 <= t <= 1 and abs(point-(start + delta*t)) <= tolerance


def _leader(record, leaders):
    """The first text baseline runs along the shelf; the other end is the pointer."""
    from pymupdf import Point
    if not record.get('layout'):
        return None
    line = record['layout']['lines'][0]; span = line['spans'][0]
    origin = Point(span['origin']); size = span['size']; hits = []
    for path, parts in leaders:
        _, a, b = parts[-1]; delta = b-a
        if abs(delta) < size or abs(_dot(delta/abs(delta),line['dir'])) < .998:
            continue
        # Tiny overrun at the very start of a shelf is CAD stroke quantization.
        axis = delta/abs(delta)
        if _on(origin, a-axis*.2, b+axis*.2, size*.18):
            hits.append((path, parts[0][1]))
    return _one(hits)


def _near_segment(point, a, b):
    return min(abs(point-a), abs(point-b)) <= .15 or _on(point,a,b,.15)


def _curve_may_touch(point, controls, depth=0):
    # A cubic stays inside the bounds of its control points. Subdivide rather
    # than treating the entire bounding box of a curved circle as a crossing.
    a,b,c,d = controls
    if any(point[i] < min(p[i] for p in controls)-.15 or point[i] > max(p[i] for p in controls)+.15 for i in (0,1)):
        return False
    if depth==5:
        return True  # unresolved near hit: abstain
    ab,bc,cd = (a+b)/2,(b+c)/2,(c+d)/2
    x,y = (ab+bc)/2,(bc+cd)/2; mid = (x+y)/2
    return _curve_may_touch(point,(a,ab,x,mid),depth+1) or _curve_may_touch(point,(mid,y,cd,d),depth+1)


def _power_stroke_at(p, point):
    box = p['rect']
    if not (box.x0-.15 <= point.x <= box.x1+.15 and box.y0-.15 <= point.y <= box.y1+.15):
        return False
    if p['type']=='f':
        return True  # unknown filled network object at this point
    for kind,*args in p['items']:
        if (kind=='l' and _near_segment(point,*args)) or (kind=='c' and _curve_may_touch(point,args)):
            return True
        if kind not in ('l','c'):
            return True  # unsupported shape touching the candidate box
    return bool(p['closePath'])  # closing edge not necessarily listed


def _links(page, caption, labels, other_captions):
    drawings = page.get_drawings()
    polylines = [(p, parts) for p in drawings if (parts := _segments(p))]
    leaders = [(p,s) for p,s in polylines if p['color']==(0,0,0) and 2<=len(s)<=4]
    leader = _leader(caption, leaders)
    if not leader:
        return
    # At a crossing the pointer must touch only one power path. The drawing
    # layer identifies the network, not its owner; ownership is in the caption.
    # A broad electrical-layer name can veto a crossing, never prove ownership.
    network = [p for p in drawings if 'электр' in (p.get('layer') or '').casefold()]
    power = [(p,s) for p in network if 'объекты электропередачи' in p['layer'].casefold() and (s := _segments(p))]
    hit = _one((p,s) for p,s in power if any(_on(leader[1],a,b,.15) for _,a,b in s))
    if not hit:
        return
    path, parts = hit
    for other in other_captions:
        pointer = _leader(other, leaders)
        if not pointer or any(_near_segment(pointer[1],a,b) for _,a,b in parts):
            return  # missing leader, or a second route label points to this wire
    if any(p is not path and _power_stroke_at(p,leader[1]) for p in network):
        return
    vertices = [parts[0][1], *[b for _,a,b in parts]]
    arrows = [(rec,m,arrow) for rec,m in labels if (arrow := _leader(rec,leaders))]
    # Endpoints first to preserve the existing book's row allocation.
    for i in (0, len(parts), *range(1,len(parts))):
        end = vertices[i]; bend = 0 < i < len(parts)
        adjacent = {j for j in (i-1,i) if 0<=j<len(parts)}
        if {j for j,(_,a,b) in enumerate(parts) if _near_segment(end,a,b)} != adjacent:
            continue  # self-intersection or repeated node
        if any(p is not path and _power_stroke_at(p,end) for p in network):
            continue  # another crossing or branching power stroke
        if bend:
            a,b = end-vertices[i-1],vertices[i+1]-end
            if not abs(a) or not abs(b) or abs(_dot(a/abs(a), b/abs(b))) >= .998:
                continue  # straight-through subdivision or backtracking
        symbol = _one(p for p in drawings if p['type']=='s' and p['color']==path['color'] and len(p['items'])==1
                      and p['items'][0][0]=='qu' and p['rect'].contains(end)
                      and abs((p['rect'].tl+p['rect'].br)/2-end)<.15)
        if not symbol:
            continue
        single = _one((rec,m,arrow) for rec,m,arrow in arrows if abs(arrow[1]-end)<.15)
        if single:
            rec, match, arrow = single
            yield i, bend, rec, match, {'caption_leader':leader[0]['seqno'], 'line':path['seqno'],
                               'symbol':symbol['seqno'], 'pole_leader':arrow[0]['seqno']}, {
                'caption_tip':list(leader[1]), 'line_vertices':[list(v) for v in vertices],
                'pole_tip':list(arrow[1])}


def _family(blocks, route):
    # Sections 1 and 2 of the same plan note identify the circuit and its
    # drawing series. Do not use a series appearing anywhere else on the page.
    notes = [r for r in blocks if re.match(r'ВЛИ-0[.,]4кВ:\s+1\.', r['text'], re.I)]
    note = _one(notes)
    if note:
        text = _flat(note['text']); first, sep, rest = text.partition(' 2. ')
        stations = re.findall(r'\b[КС]?ТП-\d+(?:/\d+)?\b', first, re.I)
        feeders = re.findall(r'\bЛ\.\d+(?:/\d+)?\b', first, re.I)
        series = re.findall(r'по типовому альбому Шифр (\d+\.\d+)\b',rest.partition(' 3. ')[0],re.I)
        if (sep and [_key(s) for s in stations]==[_key(route['supply'])]
                and [_key(f) for f in feeders]==[_key(route['feeder'])]
                and re.search(r'д\s*о участка заявителя ВЛИ-0[.,]4кВ',first,re.I)
                and not re.search(r'\b(?:или|либо|не|демонтаж)\b', first+' '+rest.partition(' 3. ')[0],re.I)
                and len(series)==1):
            return note, series[0]
    return None


def plan_supports(pdf, index, routes, facts):
    import pymupdf
    route = _one(r for r in routes if r['sheet']==_SHEET)
    if not route or route.get('possible_overlap_ids'):
        return []
    posts = [f for f in facts if f['role']=='support.pole_count' and f['sheet']==_SHEET]
    pages = {index[f['refs'][0]]['page'] for f in posts}
    if len(pages)!=1:
        return []
    n, = pages
    with pymupdf.open(pdf) as doc:
        page = doc[n-1]; blocks = _page_blocks(page,index); by_ref = {r['ref']:r for r in blocks}
        captions = list(_captions(blocks,[route])); family = _family(blocks,route)
        group = _one(r for r in blocks if _GROUP.fullmatch(_flat(r['text'])))
        legend = _one(r for r in blocks if re.search(r'порядковый номер опоры ВЛИ-0\s*[.,]\s*(?:38|4)кВ по проекту;',
                                                     _flat(r['text']),re.I)
                      and 'тип опоры по типовому проекту;' in _flat(r['text']).casefold())
        if len(captions)!=1 or not family or not group or not legend:
            return []
        refs = captions[0][-1]; note, series = family
        labels = [(r,m) for r in blocks if (m:=_LABEL.fullmatch('\n'.join(x.strip() for x in r['text'].strip().splitlines())))]
        results = []
        # Discovery can miss an owner. Read competing wire labels before the
        # known-route filter discards them, even if their lengths are unreadable.
        others = [r for r in blocks if r['ref'] != refs[0] and _CAPTION.fullmatch(_flat(r['text']))]
        for i,bend,rec,m,paths,vertices in _links(page,by_ref[refs[0]],labels,others):
            number = int(m[1]); mark = m[2]
            if sum(label[1]==m[1] for _,label in labels)!=1:
                continue  # the ledger number cannot disambiguate two plan labels
            post = _one(f for f in posts if f.get('support_numbers')==[number] and group['ref'] in f['refs'])
            anchor = re.compile(rf'{number}\s+{re.escape(mark)}\s+Шифр {re.escape(series)}-\d+',re.I)
            if not post or not any(anchor.fullmatch(_flat(index[ref]['text'])) for ref in post['refs']):
                continue
            results.append(dict(entity_id=f"support:{route['id']}:{number}",route_id=route['id'],
                                page=n, number=number, mark=mark, posts=post['value'], path_ids=paths,
                                support_attributes=post['support_attributes'],
                                vertex_index=i, vertex_role='bend' if bend else 'terminal',
                                geometry_pt=vertices, refs=list(dict.fromkeys([*route['refs'],*refs,rec['ref'],
                                note['ref'],legend['ref'],*post['refs']])), raw=rec['text'].strip()+'\n'+post['raw']))
    return [r for r in results if sum(x['number']==r['number'] for x in results)==1]
