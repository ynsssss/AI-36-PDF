"""Recognize an explicitly bounded new branch, not the entire reconstructed feeder."""
import hashlib
import re


_PATTERN = re.compile(
    r'^(?:[•▪]|\d+[.)])?\s*строительство участка (ВЛ[ИЗ]?)\s*[- ]?\s*(0[,.]4|6|10)\s*кВ с '
    r'реконструкцией (ВЛ[ИЗ]?)\s*[- ]?\s*(0[,.]4|6|10)\s*кВ '
    r'((?:Л|Ф)\s*\.?\s*\d+)\s+((?:КТП|СТП)\s*[-№]?\s*\d+)\*? '
    r'от (оп(?:оры)?\.?\s*№?\s*\d+(?:/\d+)?) до (участка заявителя)\.?$', re.I)


def branch_routes(digest, sources):
    found = {}
    for ref, rec in sources.items():
        lines = rec['text'].splitlines()
        for i, line in enumerate(lines):
            if not re.match(r'^\s*(?:[•▪]|\d+[.)])?\s*строительство участка ',line,re.I):
                continue
            for n in range(1, min(4,len(lines)-i)+1):
                text=' '.join(' '.join(lines[i:i+n]).split())
                m=_PATTERN.fullmatch(text)
                if not m: continue
                kind,v,old_kind,old_v,feeder,supply,start,end=m.groups()
                if v.replace(',','.')!=old_v.replace(',','.'): break
                # Do not take a short prefix in front of a competing continuation.
                if i+n<len(lines) and re.match(r'^\s*(?:[,/;]|или\b|либо\b|и\s+(?:от|до|КТП|СТП|опор))',lines[i+n],re.I): break
                norm=lambda s: re.sub(r'[.\s№-]','',s.casefold().replace(',','.'))
                voltage=float(v.replace(',','.')); key=(voltage,norm(kind),norm(old_kind),norm(feeder),norm(supply),norm(start),norm(end))
                entity=found.setdefault(key, {'id':'route:'+hashlib.sha256(repr((digest,'bounded_branch',key)).encode()).hexdigest()[:20],
                    'name':f'Участок {kind} {v} кВ от {start} до {end} ({feeder} {supply})','kind':'ВЛ','voltage':voltage,
                    'feeder':feeder,'supply':supply,'sheet':'ВЛ-0,4кВ' if voltage==0.4 else 'ВЛ-6-10кВ',
                    'works':[text[:m.start(5)].strip()],'refs':[], 'readings':{},
                    'scope':'bounded_branch','start':start,'end':end,'source_clauses':[], 'source_spans':[]})
                entity['source_spans'].append({'ref':ref,'start_line':i,'end_line_exclusive':i+n})
                if ref not in entity['refs']: entity['refs'].append(ref)
                if text not in entity['source_clauses']: entity['source_clauses'].append(text)
                break
    return list(found.values())
