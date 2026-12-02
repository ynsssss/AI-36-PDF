"""Offline multi-circuit completion over checked sources and optional reviewed readings."""
from collections import defaultdict
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile

from openpyxl import load_workbook

from .mapping import map_structured_facts
from .pdf_extract import extract_pdf
from .project_appendix import extend
from . import project_hv_continuation as hv
from .project_material_scope import base_material_rows
from .project_dedicated_feeder import assignment_work_scope
from .project_existing_feeder import assignment_supply_notes, collect_existing_feeders
from .project_terminal_support import plan_supports
from .project_note_display import project_display
from .project_cable_journal import native_journal
from .project_routes import discover, evidence_index
from .template import export_workbook
from .validation import require_valid


def read(path):
    return json.loads(Path(path).read_bytes())


def sha(path):
    with Path(path).open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def checked(path, digest):
    if sha(path) != digest: raise ValueError(f'SHA mismatch: {Path(path).name}')


def load_base(receipt, digest, blank):
    if not receipt: return [], []
    receipt = Path(receipt); r = read(receipt)
    if (r['source_document_sha256'],r['blank_template_sha256'],r['template_integrity']) != (digest,sha(blank),'passed'):
        raise ValueError('Base belongs to another document/template or failed integrity')
    book = receipt.parent / Path(r['output_workbook']['path']).name
    checked(book, r['output_workbook']['sha256'])
    for n,h in r['sidecar_sha256'].items():
        if n!=Path(n).name: raise ValueError('Unbound base sidecar')
        checked(receipt.parent/n,h)
    trace = book.with_suffix('.mapping_trace.json')
    if trace.name not in r['sidecar_sha256']: raise ValueError('Unbound base trace')
    entries = read(trace)['entries']; annotations = []
    if len(entries)!=r['writes']: raise ValueError('Base count mismatch')
    base = load_workbook(book); tmpl = load_workbook(blank)
    try:
        for ws in base:
            for c in list(ws._cells.values()):
                if not c.comment: continue
                before = tmpl[ws.title][c.coordinate].comment
                if before and before.text==c.comment.text: continue
                s = c.comment.text.removeprefix(before.text+'\n') if before else c.comment.text
                annotations.append({'sheet':ws.title,'cell':c.coordinate,'comment':s})
    finally: base.close(); tmpl.close()
    return entries, annotations


NEW = 'Характеристики строящегося/реконструируемого объекта / '
HEAD = {'line.name':NEW+'Наименование', 'line.kind':NEW+'Объект','conductor.mark':NEW+'Марка',
        'cable.mark':NEW+'Марка','line.nominal_voltage_kv':NEW+'Уровень напряжения, кВ',
        'cable.voltage_kv':NEW+'Уровень напряжения, кВ','length.route_km':NEW+'Протяженность по трассе, км',
        'cable.route_km':NEW+'Протяженность по трассе, км','cable.installed_km':NEW+'Протяженность кабеля, км',
        'length.wire_km':NEW+'Протяженность провода, км'}


def reviewed_line_rows(facts):
    """Summarize admitted reviewed fields without promoting them to discovery results."""
    by_owner = defaultdict(lambda: defaultdict(list))
    for fact in facts:
        if fact['source_role'] == 'reviewed_pdf' and fact['field_key'] in (
                'line.name', 'line.kind', 'line.nominal_voltage_kv', 'cable.voltage_kv'):
            by_owner[fact['entity_id']][fact['field_key']].append(fact)
    rows = []
    for fields in by_owner.values():
        def values(group):
            return {f['normalized_value'] for f in group}
        names, kinds = fields['line.name'], fields['line.kind']
        if len(values(names)) != 1 or len(values(kinds)) != 1:
            continue
        name, kind = names[0]['normalized_value'], kinds[0]['normalized_value']
        if kind not in ('ВЛ', 'КЛ'):
            continue
        volts = fields['cable.voltage_kv' if kind == 'КЛ' else 'line.nominal_voltage_kv']
        detail, used = kind, names + kinds
        if len(values(volts)) == 1:
            detail += '; ' + str(volts[0]['normalized_value']).replace('.', ',') + ' кВ'
            used += volts
        pages = sorted({p['page'] for f in used for p in f['provenance']})
        rows.append(['Участок по сверке с PDF', name, detail + '. Страницы PDF: ' + ', '.join(map(str,pages))])
    return rows


_CAD_ROW_FIELDS = {
    'support.drawing_label': ('O', 'проектный номер'),
    'support.plan_mark': ('P', 'марка опоры'),
    'support.pole_count': ('T', 'количество стоек'),
}
_CAD_SUPPORT_FIELDS = {**_CAD_ROW_FIELDS,
    'support.pole_mark': ('U', 'марка стойки'),
    'support.kind': ('V', 'тип опоры'),
    'support.anchor_required': ('X', 'анкерная опора'),
}


def _admit_route_writes(mapped_writes, required_route, headers, routes, notes, overflow):
    """A proposed line block is usable only if its own name survived mapping."""
    admitted = {w['entity_id'] for w in mapped_writes if w['field_key']=='line.name'
                and w['row_role']=='line_header' and headers.get(w['entity_id'])==(w['sheet'],w['row'])
                and w['value']==routes[w['entity_id']]['name']}
    for route_id in (set(required_route.values()) | headers.keys()) - admitted:
        overflow.add(route_id)
    for route_id in sorted(headers.keys() - admitted):
        route = routes[route_id]
        notes.append({'owner':route['name'], 'text':route['name'], 'refs':route['refs'],
                      'reason':f"Лист «{route['sheet']}»: название участка не записано. Связанные поля не перенесены в блок линии."})
    return [w for w in mapped_writes if w['fact_id'] not in required_route
            or required_route[w['fact_id']] in admitted], admitted


def _finish_support_placements(poles, mapped_writes, routes, notes, admitted_headers):
    """Recognition alone is not a write. Reconcile each planned cell after mapping."""
    accepted = {(w['entity_id'],w['field_key'],w['sheet'],w['cell']) for w in mapped_writes
                if w['row_role']=='support' and w['entity_id']==w['row_entity_id']}
    counts = dict(detected=len(poles), written=0, partial=0, not_written=0)
    for p in poles:
        pos = p['placement']; sheet = pos['sheet']
        if p['route_id'] not in admitted_headers:
            pos['reason'] = 'no_line_header'
        written = {k:c for k,c in pos['planned_cells'].items()
                   if (p['entity_id'],k,sheet,c) in accepted}
        missing = [k for k in (*_CAD_ROW_FIELDS, *p['support_attributes']) if k not in written]
        status = 'written' if not missing else 'partial' if written else 'not_written'
        pos.update(status=status, written_cells=written, missing_fields=missing)
        counts[status] += 1
        if not missing:
            continue
        reason = pos['reason'] or 'mapping_rejected'
        pos['reason'] = reason
        if reason=='no_line_header':
            explanation = 'В штатном листе не записано название участка этой опоры.'
        elif reason=='no_free_row':
            explanation = 'Под строкой участка нет свободной строки с разрешёнными ячейками для опоры.'
        else:
            explanation = 'Проверка полей шаблона отклонила запись: '+', '.join(_CAD_SUPPORT_FIELDS[k][1] for k in missing)+'.'
        notes.append({'entity_id':p['entity_id'], 'owner':f"Проектная опора №{p['number']} — {routes[p['route_id']]['name']}",
                      'text':p['raw'], 'refs':p['refs'], 'reason':f'Лист «{sheet}». {explanation}'})
    return counts


def project_book(args, *, automatic=None):
    output = Path(args.output).resolve(); result = output.with_suffix('.project.json')
    if output.suffix.lower()!='.xlsx' or output.exists() or result.exists(): raise ValueError('Use a new .xlsx destination')
    if args.prepared:
        checked(args.prepared,args.prepared_sha256); doc=read(args.prepared)
    else: doc=extract_pdf(args.pdf)
    digest=doc['document']['sha256']; checked(args.pdf,digest)
    require_valid('extracted_document', doc); profile=read(args.profile); require_valid('template_profile',profile)
    checked(args.template,profile['blank_template_sha256'])
    base, annotations=load_base(args.base,digest,args.template)
    if automatic is None:
        index=evidence_index(doc); journal, journal_notes=native_journal(args.pdf, doc); index.update(journal)
        routes,notes,stations=discover(doc,index); notes.extend(journal_notes)
    else:
        index, routes, notes, stations = (automatic[k] for k in ('index','routes','notes','stations'))
        notes = list(notes)
    positions=defaultdict(set)
    objects=[['Линия / объект','Статус','Вид работ','Питающий пункт / связь','Лист','Источник в PDF']]
    overlap_rows = {r['id']: i for i, r in enumerate(routes, 2)} if any(r.get('possible_overlap_ids') for r in routes) else {}
    if overlap_rows:
        objects[0].append('Примечания')
    materials=[['Область применения','Категория','Наименование / марка','Количество','Единица','Источник в PDF','Условия применения','Связь с листом']]
    facts=[]; binds=[]; row_entities=defaultdict(dict); line_headers={}; required_route={}
    hv_rows, hv_trace = [hv.HEADERS], []
    extra = [['Объект / область', 'Характеристика', 'Значение', 'Единица', 'Чтение PDF', 'Лист', 'Источник', 'Статус / условия']]
    extra_facts = automatic['facts'] if automatic is not None else []
    overflow = set()

    for w in base:
        positions[w['sheet']].add(w['row'])
    def pages(refs): return 'Страницы PDF: '+', '.join(str(p) for p in sorted({index[r]['page'] for r in refs}))
    def put(entity,field,value,unit,raw,refs,sheet,cell,role,method, *, owns_row=True, route_id=None):
        if not refs or any(r not in index for r in refs): raise ValueError('Source locator not found')
        match=re.fullmatch(r'([A-Z]+)([1-9][0-9]*)', cell)
        if not match: raise ValueError('Invalid project target: '+cell)
        col, row=match[1], int(match[2]); header=profile['sheets'][sheet]['header_paths'][col]
        fid=f'{entity}:{field}:{sheet}:{cell}'
        if route_id is not None:
            required_route[fid] = route_id
        facts.append({'fact_id':fid,'entity_id':entity,'field_key':field,'status':'present','normalized_value':value,'raw_value':raw,'unit':unit,'source_role':method,'provenance':[dict(index[r],document_sha256=digest) for r in refs]})
        binds.append({'fact_id':fid,'entity_id':entity,'sheet':sheet,'cell':cell,'row':row,'row_role':role,'semantic_header_path':header})
        if owns_row:
            row_entities[sheet][row]=entity
    for route in routes:
        sheet=route['sheet']; refs=route['refs']; entity=route['id']
        overlaps = route.get('possible_overlap_ids', [])
        status = 'Возможное совпадение участков' if overlaps else 'Проектный участок'
        objects.append([route['name'],status,', '.join(route['works']),route['supply'],sheet,pages(refs)])
        if overlap_rows:
            note = ''
            if overlaps:
                rows = ', '.join(str(overlap_rows[r]) for r in overlaps)
                reading = '; '.join(route['source_clauses'])
                if len(reading) > 12000:
                    reading = reading[:12000] + '… Полное чтение в журнале проекта.'
                note = f'Не установлено, один это участок или разные. Сопоставьте со строками {rows}. Чтение PDF: {reading}'
            objects[-1].append(note)
        if sheet not in profile['sheets'] and automatic is not None:
            overflow.add(entity)
            continue
        layout=profile['sheets'][sheet]; first=layout['body_start_row']
        names=[w for w in base if w['sheet']==sheet and w['field_key']=='line.name']
        norm=lambda t:re.sub(r'[\s.\-]','',t.casefold())
        if any(norm(w['value'])==norm(route['name']) for w in names): continue
        candidates=range(first,layout.get('body_end_row',layout['max_row'])+1)
        # The legacy HV sheet has one fixed line block, not sixty independent lines.
        if sheet=='ВЛ-6-10кВ': candidates=[first] if not positions[sheet] else []
        row=next((r for r in candidates if r not in positions[sheet] and (sheet.startswith('КЛ') or r<=layout.get('notes',{}).get('engineering_body_end_row',layout['max_row']))),None)
        if row is None and sheet=='ВЛ-6-10кВ':
            dest = hv.add_route(hv_rows, hv_trace, route, index, digest, notes)
            objects[-1][4] = f'{hv.SHEET}!A{dest}'
            overflow.add(entity)
            continue
        if row is None:
            overflow.add(entity)
        values={'line.name':[(route['name'],None,route['name'],refs)],'line.kind':[(route['kind'],None,route['name'],refs)],('cable.voltage_kv' if route['kind']=='КЛ' else 'line.nominal_voltage_kv'):[(route['voltage'],'кВ',route['name'],refs)]}
        for field,ls in route['readings'].items(): values[field]=[(q['value'],q['unit'],q['raw'],q['refs']) for q in ls]
        for field,variants in values.items():
            v,u,raw,source=variants[0]; cols=[c for c,h in layout['header_paths'].items() if h==HEAD.get(field)]
            if len({(q[0],q[1]) for q in variants}) == 1:
                source = list(dict.fromkeys(r for item in variants for r in item[3]))
            dest=(row+1 if sheet=='ВЛ-6-10кВ' and row and field=='conductor.mark' else row)
            if dest is None or len(cols)!=1 or len({q[0] for q in variants})!=1:
                for val,un,txt,rs in variants: notes.append({'owner':route['name'],'text':txt,'reason':'Нет отдельной строки, однозначного поля или единственного значения','refs':rs})
                continue
            put(entity,field,v,u,raw,source,sheet,cols[0]+str(dest),'line_header','pdf_clause',route_id=entity)
            if field == 'line.name':
                line_headers[entity] = (sheet, dest)
        if row: positions[sheet].add(row)
    poles = plan_supports(args.pdf,index,routes,extra_facts) if automatic is not None else []
    route_by_id = {r['id']:r for r in routes}
    for pole in poles:
        placement = pole['placement'] = {'sheet':route_by_id[pole['route_id']]['sheet'], 'planned_cells':{}, 'reason':None}
        anchor = line_headers.get(pole['route_id'])
        if not anchor:
            placement['reason'] = 'no_line_header'
            continue
        sheet, header_row = anchor
        layout = profile['sheets'][sheet]
        values = {'support.drawing_label':(f"Проектная опора №{pole['number']}",None),
                  'support.plan_mark':(pole['mark'],None),'support.pole_count':(pole['posts'],'шт')}
        values.update((k,(v,None)) for k,v in pole['support_attributes'].items())
        row = next((r for r in range(header_row+1,layout['notes']['engineering_body_end_row']+1)
                    if r not in positions[sheet] and all(col+str(r) in layout['allowed_write_cells']
                                                         for col, _ in _CAD_ROW_FIELDS.values())),None)
        if row is None:
            placement['reason'] = 'no_free_row'
            continue
        for field,(value,unit) in values.items():
            col = _CAD_SUPPORT_FIELDS[field][0]
            if col not in layout['header_paths']:
                continue  # reconciled as a missing field, not a lost support
            cell = col+str(row)
            placement['planned_cells'][field] = cell
            put(pole['entity_id'],field,value,unit,pole['raw'],pole['refs'],sheet,cell,'support',
                f"cad_{pole['vertex_role']}_and_ledger",route_id=pole['route_id'])
        positions[sheet].add(row)
    scope = assignment_work_scope(routes, index) if automatic is not None else None
    if scope and scope[0] in line_headers:
        route_id, raw, refs = scope
        sheet, row = line_headers[route_id]
        layout = profile['sheets'][sheet]
        cols = [c for c,h in layout['header_paths'].items() if h=='Технические решения в полном объеме (Строительно-монтажные работы)']
        if len(cols)==1 and cols[0]+str(row) in layout['allowed_write_cells']:
            put('project:doc:'+digest,'project.technical_solutions','По заданию на проектирование:\n'+raw,
                None,raw,refs,sheet,cols[0]+str(row),'line_header','assignment_work_scope',owns_row=False,route_id=route_id)
    feeders = collect_existing_feeders(digest, routes, index) if automatic is not None else []
    # Place supply-side properties beside the bound branch, not on its entity.

    for feeder in feeders:
        owners = [r for r in routes if r['id'] in feeder['route_ids']]
        objects.append([feeder['designation'], 'Существующий питающий фидер', '',
                        '; '.join(r['name'] for r in owners), owners[0]['sheet'], pages(feeder['refs'])]
                       + (['Подтверждена линия, а не номер опоры присоединения.'] if overlap_rows else []))
        for route in owners:
            anchor = line_headers.get(route['id'])
            if not anchor:
                continue  # the source object remains visible in the register
            sheet, row = anchor
            layout = profile['sheets'][sheet]
            for field, suffix, value, unit in [('line.existing_kind','Объект',feeder['kind'],None),
                    ('line.existing_voltage_kv','Уровень напряжения, кВ',feeder['voltage_kv'],'кВ')]:
                cols = [c for c,h in layout['header_paths'].items() if h=='Характеристики существующего объекта / '+suffix]
                if len(cols)!=1 or cols[0]+str(row) not in layout['allowed_write_cells']:
                    continue
                put(feeder['id'],field,value,unit,'\n'.join(feeder['readings']),feeder['refs'],sheet,
                    cols[0]+str(row),'line_header','existing_feeder_origin_and_label',owns_row=False,route_id=route['id'])
    review=read(args.review) if args.review else {}
    if review:
        if not args.prepared or review['document_sha256']!=digest or review['prepared_sha256']!=sha(args.prepared) or review['blank_sha256']!=sha(args.template): raise ValueError('Review identity mismatch')
        if review.get('base_sha256')!=(sha(args.base) if args.base else None): raise ValueError('Review belongs to another base')
        # Sharing a sheet does not prove a reviewed header belongs to an automatic circuit.
        statement_sheets = {r['sheet'] for r in routes if r.get('scope') == 'explicit_statement'}
        overlap = statement_sheets & {w['sheet'] for w in review.get('fields', []) if w['role'] == 'line_header'}
        if overlap:
            raise ValueError('Cannot safely combine automatic statement routes with reviewed line headers on: '
                             + ', '.join(sorted(overlap)))
    materials.extend(base_material_rows(base, index, review.get('material_scope_corrections', []), digest))
    if review:
        # Do not publish a disputed measurement as an unconditional numeric total.
        # This changes only the new export; the signed prior trace remains intact.
        for hold in review.get('withhold_measurements', []):
            hits=[w for w in base if all(w[k]==hold[k] for k in ('sheet','cell','entity_id','field_key','value'))]
            if len(hits)!=1 or hold['field_key'] not in ('length.route_km','length.wire_km') or not hold['reason']:
                raise ValueError('Withholding does not identify one prior measurement')
            if not hold['refs'] or any(k not in index for k in hold['refs']): raise ValueError('Missing conflict sources')
            base.remove(hits[0]); annotations=[a for a in annotations if (a['sheet'],a['cell'])!=(hold['sheet'],hold['cell'])]
            notes.append({'owner':hold['sheet']+'!'+hold['cell'],'text':hold['reading'],'reason':hold['reason'],'refs':hold['refs']})
        for item in review.get('objects',[]): objects.append([item['name'],item['status'],item['work'],item['relation'],item['sheet'],pages(item['refs'])]);
        for w in review.get('fields',[]):
            put(w['entity'],w['field'],w['value'],w.get('unit'),w['reading'],w['refs'],w['sheet'],w['cell'],w['role'],'reviewed_pdf')
            annotations.append({'sheet':w['sheet'],'cell':w['cell'],'comment':'Сверено с PDF: '+w['reading']+'\nСвязующие источники: '+', '.join(w['refs'])})
        for m in review.get('materials',[]): materials.append([m['scope'],m.get('category') or 'Прочее',m['mark'],m['quantity'],m['unit'],pages(m['refs']),m['basis'],m['link']])
        notes.extend(review.get('notes',[]))
    mapped=map_structured_facts({'document':doc['document'],'facts':facts},profile,bindings=binds,row_entities=row_entities)
    if len(mapped['writes'])!=len(binds) and automatic is None:
        raise ValueError('Rejected project binding: '+str(mapped['review_issues']))
    scoped_writes = mapped['writes']
    if automatic is not None:
        scoped_writes, admitted = _admit_route_writes(scoped_writes,required_route,line_headers,route_by_id,notes,overflow)
        support_counts = _finish_support_placements(poles,scoped_writes,route_by_id,notes,admitted)
        if scope and scope[0] not in admitted:
            notes.append({'owner':'Проект — задание на проектирование', 'text':scope[1], 'refs':scope[2],
                          'reason':'Текст работ не перенесён: в штатном листе не записано название участка.'})
    else:
        support_counts = {}
    writes=base+scoped_writes; note_table=[['Объект','Сведения','Причина / ограничение','Источник']]
    for n in notes: note_table.append([n['owner'],n['text'],n['reason'],pages(n['refs'])]);
    writes, display_archive = project_display(writes, note_table, materials)
    summary=[['Сведения о проекте','Значение','Основание / ограничение']]
    kinds=sorted({r['kind'] for r in routes})
    reviewed_rows = reviewed_line_rows(facts)
    if reviewed_rows:
        summary.append(['Виды участков, найденные автоматически', ', '.join(kinds) or 'Не найдены',
                        'Результат автоматического поиска; участки по сверке с PDF приведены отдельно.'])
        summary.extend(reviewed_rows)
    else:
        summary.append(['Обнаруженные виды участков',', '.join(kinds) or 'Не определены','Это компоненты, не присвоенный проекту код АИС.'])
    for w in base:
        if w['field_key'] in ('project.object_type','project.work_kind'):
            summary.append(['Тип проекта' if w['field_key']=='project.object_type' else 'Вид работ по проекту',w['value'],w['sheet']+'!'+w['cell']])
    for r in routes:
        summary.append(['Вид работ по участку: '+r['name'],', '.join(r['works']),pages(r['refs'])])
    for kind in ('КТП','СТП'):
        rs=[s['ref'] for s in stations if s['kind']==kind]
        summary.append(['Установка '+kind,'Указана в тексте' if rs else 'Не установлено',pages(rs) if rs else 'Упоминание питающего пункта само по себе не подтверждает установку.'])
    tables={'Сводка проекта':summary,'Объекты проекта':objects,'Материалы':materials,'Примечания и источники':note_table}
    if automatic is not None:
        summary.append(['Обработка документа', automatic['status_label'], 'Подробности приведены в отдельном отчёте.'])

        for route in routes:
            for field, variants in route['readings'].items():
                written = any(w['entity_id']==route['id'] and w['field_key']==field for w in writes + hv_trace)
                if written:
                    continue
                confirmed = len({(v['value'],v['unit']) for v in variants}) == 1
                for v in variants:
                    extra.append([route['name'], HEAD.get(field,field).removeprefix(NEW),
                                  v['value'] if confirmed else None, v['unit'],v['raw'],route['sheet'],pages(v['refs']),
                                  'Подтверждено; вне штатного поля' if confirmed else 'Разночтение; значение не выбрано'])
            for label,key in [('Начало участка','start'),('Конец участка','end')]:
                if route.get(key):
                    extra.append([route['name'],label,route[key],None,None,route['sheet'],pages(route['refs']),'По проектному описанию'])
        alternatives = defaultdict(set)
        for part in extra_facts:
            alternatives[(part['owner_id'],part['role'])].add((part['value'],part.get('unit')))
        for part in extra_facts:
            conflict = len(alternatives[(part['owner_id'],part['role'])]) > 1
            withheld = part.get('withheld_reason')
            state = (withheld or ('Владелец не установлен' if part.get('unassigned') else
                     'Разночтение; значение не выбрано' if conflict else 'Подтверждено по PDF'))
            raw = part['raw']
            if len(raw) > 12000:
                raw = raw[:12000] + '… Полное чтение в журнале проекта.'
            source = pages(part['refs'])
            if part.get('cells'):
                source += '; ячейки: ' + ', '.join(c['ref'] for c in part['cells'][:6])
            if part.get('cell_review'):
                state += '; ячейка таблицы ниже 0.6 — не использована'
            extra.append([part['owner'],part['field'],None if withheld or conflict or part.get('unassigned') else part['value'],part.get('unit'),raw,
                          part.get('sheet'),source,'; '.join(filter(None, (state, part.get('condition'))))])
        materials.extend([[m['scope'],m['category'],m['mark'],m['quantity'],m['unit'],pages(m['refs']),m['basis'],m.get('link')]
                          for m in automatic.get('materials', [])])
        for item in automatic.get('model_review', []):
            if item.get('quoted') and item.get('quote_refs'):
                p = item['item']
                note_table.append(['Принадлежность не доказана', p['raw'],
                                   f'Гипотеза модели: «{p["field"]}». ' + item['reason'], pages(item['quote_refs'])])
        for note in assignment_supply_notes(routes, index):
            notes.append(note)
            note_table.append([note['owner'], note['text'], note['reason'], pages(note['refs'])])
        ledger_rows = [['Группа по ведомости', 'Наименование', 'Обозначение или ссылка',
                        'Кол. по строке PDF', 'Номера опор в строке', 'Распределение по опорам',
                        'Лист по классу напряжения (не привязка)', 'Источник']]
        for row in automatic.get('apparatus_ledger', {}).get('rows', []):
            if not row['publishable']:
                continue
            if row['is_grounding_scope']:
                distribution = 'Объём заземления, не количество аппаратов.'
            elif row['local_one_per_support']:
                distribution = 'В пределах этой ведомости — по одному аппарату на каждую указанную опору.'
            else:
                distribution = 'Общее количество по строке; по опорам не распределено.'
            ledger_rows.append([row['group_label'],row['name_raw'],row['mark_raw'],row['count_value'],
                                row['n_opor_raw'],distribution,row['sheet_hint'],pages(row['source_refs'])])
        if len(ledger_rows)>1:
            tables['Ведомость аппаратов'] = ledger_rows
        if len(extra)>1:
            tables['Характеристики проекта'] = extra
    if hv_trace:
        tables[hv.SHEET] = hv_rows
    output.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        tmp=Path(tmp); report=export_workbook(args.template,tmp/'core.xlsx',profile,writes=writes,annotations=annotations)
        extend(tmp/'core.xlsx',tmp/'out.xlsx',profile,tables)
        audit={'version':'project-book.1','pdf_sha256':digest,'prepared_sha256':sha(args.prepared) if args.prepared else None,'review_sha256':sha(args.review) if args.review else None,'base_receipt_sha256':sha(args.base) if args.base else None,'xlsx_sha256':sha(tmp/'out.xlsx'),'routes':routes,'station_installation_mentions':stations,'facts':facts,'notes':notes,'reviewed':review,'validation':report['validation_report'],'writes':writes}
        audit['original_display_writes'] = display_archive
        audit['continuation_writes'] = hv_trace
        if automatic is not None:
            audit.update(project_facts=extra_facts, project_materials=automatic.get('materials', []), existing_feeders=feeders,
                         terminal_supports=[p for p in poles if p['vertex_role']=='terminal'],
                         bend_supports=[p for p in poles if p['vertex_role']=='bend'],
                         cad_support_placement=support_counts,
                         rowless_route_ids=sorted(overflow), mapping_issues=mapped['review_issues'],
                         apparatus_ledger=automatic.get('apparatus_ledger', {}),
                         table_work=automatic.get('table_work'),
                         adjudication_packets=automatic.get('adjudication_packets', []),
                         model_review=automatic.get('model_review', []))
        (tmp/'report.json').write_text(json.dumps(audit,ensure_ascii=False,indent=2),'utf-8'); os.link(tmp/'report.json',result); os.link(tmp/'out.xlsx',output)
    if automatic is not None:
        return audit
    print(json.dumps({'output':str(output),'base_writes':len(base),'added_writes':len(binds),'circuits':len(routes),'material_rows':len(materials)-1},ensure_ascii=False));return 0
