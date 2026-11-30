"""Read ruled native cable journals by the actual header/cell intersections."""
import re

from .project_routes import IDENT, LINE, WORK
from .cable_designation import DESIGNATION


def native_journal(pdf_path, doc):
    # Bound the geometry pass to candidate native pages. Scans are not a negative result.
    candidates = {p['page'] for p in doc['pages'] if any('марка кабеля' in ' '.join(b['text'].lower().split()) for b in p['native_text']['blocks'])}
    if not candidates: return {}, []
    import pymupdf
    sources, notes = {}, []
    with pymupdf.open(pdf_path) as pdf:
        for n in sorted(candidates):
            page = pdf[n-1]
            for t, table in enumerate(page.find_tables().tables):
                matrix = table.extract()
                if len(matrix)<2: continue
                clean = lambda v: ' '.join((v or '').split())
                headers = [clean(v).casefold() for v in matrix[0]]
                if not {'участок линии','вид работ','марка кабеля'}.issubset(headers) or len(set(headers))!=len(headers): continue
                for i, cells in enumerate(matrix[1:],1):
                    if len(cells)!=len(headers): continue
                    row=dict(zip(headers,map(clean,cells))); name,work=row['участок линии'],row['вид работ']; ref=f'p{n}:journal:{t}:row:{i}'
                    raw='; '.join(f'{h}: {v}' for h,v in row.items()); record={'ref':ref,'page':n,'text':raw,'method':'pdf_native_table','box':list(table.rows[i].bbox),'header_boxes':table.rows[0].cells,'cell_boxes':table.rows[i].cells,'header':matrix[0],'cells':cells,'clause':''};sources[ref]=record
                    if not re.fullmatch(WORK,work,re.I) or not re.match(r'^КЛ\b',name,re.I):
                        notes.append({'owner':name or 'Журнал','text':raw,'reason':'Вид работ или объект не подтверждает проектируемую кабельную линию','refs':[ref]});continue
                    clause=work+' '+name; m=LINE.match(clause)
                    if not m or not IDENT.fullmatch(clause[m.end():]):
                        notes.append({'owner':name,'text':raw,'reason':'Нет полного обозначения одной линии и питающего пункта','refs':[ref]});continue
                    mark=row['марка кабеля'];
                    if DESIGNATION.fullmatch(mark):clause+='; марка кабеля: '+mark
                    elif mark: notes.append({'owner':name,'text':mark,'reason':'Неоднозначная марка в ячейке журнала','refs':[ref]})
                    for label,value in row.items():
                        h=re.fullmatch(r'(длина трассы|длина кабеля),\s*(км|м)',label)
                        if h and re.fullmatch(r'\d+(?:[,.]\d+)?',value):clause+='; '+h[1]+': '+value+' '+h[2]
                        elif h and value:notes.append({'owner':name,'text':f'{label}: {value}','reason':'Не скалярная длина; итог не вычислялся','refs':[ref]})
                    record['clause']=clause
    return sources, notes
