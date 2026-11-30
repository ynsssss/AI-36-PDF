"""Evidence-only automatic row planning over a registered Excel template.

No filled workbook is an extraction source. Operational crosswalks, coordinate
systems, commissioning-date semantics and aggregate material allocation remain
outside this planner. All writes still pass through the shared mapper/exporter.
"""
from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
import json
import re

from .candidates import _page_spans, _provenance, merge_candidate_groups
from .contracts import Candidate, FactGroup, Provenance
from .decision_rules import decision_context_for_document
from .header_facts import extract_header_fact_groups
from .engineering_items import extract_engineering_items
from .narrative_equipment import extract_narrative_equipment
from .logical_engineering_rows import reconstruct_engineering_rows
from .rules import resolve_fact_group
from .structured_facts import build_structured_facts
from .validation import require_valid


ROMAN = {'I':'1', 'II':'2', 'III':'3', 'IV':'4', 'V':'5', 'VI':'6', 'VII':'7'}


def table_quantity(blocks, label_index):
    """Read only an unambiguous name → metre unit → quantity aligned row."""
    label = blocks[label_index]
    x0, y0, x1, y1 = label['bbox_px']
    cy = (y0+y1)/2
    nearby = [(i,b) for i,b in enumerate(blocks) if i != label_index
              and b['bbox_px'][0] > x1
              and abs((b['bbox_px'][1]+b['bbox_px'][3])/2-cy) <= max(y1-y0,1)*0.65]
    units = [(i,b) for i,b in nearby if str(b['text']).strip().lower() in {'м','m'}]
    if len(units) != 1:
        return None
    unit_i, unit = units[0]
    numbers = [(i,b) for i,b in nearby if b['bbox_px'][0] > unit['bbox_px'][2]
               and re.fullmatch(r'\d+(?:[.,]\d+)?', str(b['text']).strip())]
    if len(numbers) != 1:
        return None
    number_i, number = numbers[0]
    return number['text'].replace(',','.'), [label_index, unit_i, number_i]


def prepare_completion(extracted, metadata, profile, *, sheet, llm_suggestions=None, discovery=None, visual_corrections=(), verified_plan_bindings=None, standard_applications=()):
    require_valid('extracted_document', extracted)
    require_valid('template_profile', profile)
    expected_pages = set(range(1, extracted['document']['page_count'] + 1))
    readable_pages = {p['page'] for p in extracted['pages']
                      if (p.get('native_text', {}).get('status') == 'usable'
                          and (p['native_text'].get('text', '').strip() or p['native_text'].get('blocks')))
                      or (p.get('ocr', {}).get('status') == 'success' and p['ocr'].get('blocks'))}
    if readable_pages != expected_pages:
        raise ValueError('Completion requires readable evidence for every page; missing: '
                         + ', '.join(map(str, sorted(expected_pages - readable_pages))))
    if sheet not in profile['sheets']:
        raise ValueError('Selected sheet is not registered in the profile')
    if metadata is not None and metadata['source_document_sha256'] != extracted['document']['sha256']:
        raise ValueError('Completion metadata belongs to a different PDF')
    if discovery is not None or extracted['document']['sha256'] != '161c0310679bc018945aa070d5f794c8161ffca4011c341acea76dadcc808594':
        from .generic_completion import prepare_generic_completion
        return prepare_generic_completion(extracted,metadata,profile,sheet=sheet,
                                          discovery=discovery,llm_suggestions=llm_suggestions, visual_corrections=visual_corrections,
                                          verified_plan_bindings=verified_plan_bindings,
                                          standard_applications=standard_applications)
    # Keep the independently verified Havan pilot isolated, not a generic fallback.
    if metadata is None:
        raise ValueError('The verified Havan pilot requires AIS project metadata')
    if standard_applications:
        raise ValueError('Standard applications require generic completion with validated discovery')
    if sheet != 'ВЛ-0,4кВ':
        raise ValueError('Automatic completion pilot is currently validated only for Havan / ВЛ-0,4кВ')
    project = f"project:{metadata['object_id']}:pd:{metadata['pd_id']}"
    digest = extracted['document']['sha256']
    groups = merge_candidate_groups(extracted)
    groups.extend(extract_header_fact_groups(extracted, project_entity_id=project))
    additions = defaultdict(list)
    plan_labels = defaultdict(list)
    legends = defaultdict(list)
    poles = []
    plan_bound_materials = {}

    def add(key, entity, value, page, span, *, raw=None, provenance=None):
        proof = tuple(provenance or (_provenance(digest,page['page'],page,span),))
        additions[key,entity].append(Candidate(
            raw_value=span['text'] if raw is None else raw, normalized_value=value,
            unit='km' if key.startswith('length.') else None,
            semantic_type=key.replace('.','_'), source_role='document_text',
            provenance=proof, ocr_confidence=span.get('score'), context_confidence=None,
        ))

    for page in extracted['pages']:
        spans = _page_spans(page)
        native = page.get('native_text',{})
        text = native.get('text','') if native.get('status') == 'usable' else ''
        if 'ЗАДАНИЕ' in text and 'НА ПРОЕКТИРОВАНИЕ' in text:
            span = {'text':text,'method':'direct_text','engine':'PyMuPDF','config':{}}
            title = re.search(r'\(ДО\s*35\s*КВ\)\s*\n([^\n]+)\s*\n1\.',text,re.I)
            if title:
                add('project.full_title',project,title[1].strip(),page,span,raw=title[1])
            department = re.search(r'Главный инженер\s+([^\n]+)',text)
            if department:
                add('project.department',project,department[1].strip(),page,span,raw=department[1])
            works = re.search(r'Строительно-монтажные работы:\s*(.*?)\n\s*21\.',text,re.S)
            if works:
                add('project.technical_solutions',project,works[1].strip(),page,span,raw=works[1])
        # A stand-alone line heading establishes the name, not an inferred
        # operational designation or a partial contract identifier.
        if text:
            heading = re.match(r'\s*(ВЛ[^\n]+\nКТП\s*-\s*\d+)\s*\n',text,re.I)
            if heading:
                span = {'text':heading[1],'method':'direct_text','engine':'PyMuPDF','config':{}}
                add('line.name','line:1',' '.join(heading[1].split()),page,span)
                add('line.kind','line:1','Линия',page,span)
                add('line.existing_kind','line:1','Линия',page,span)
        for span in spans:
            value = span['text']
            for branch in re.finditer(r'([А-ЯЁ][а-яё]+\s+электрические\s+сети)', value):
                add('project.branch', project, ' '.join(branch[1].split()), page, span, raw=branch[1])
            for kind, pattern in [
                ('wind', r'район\s+по\s+(?:ветровому\s+давлению|ветру)\s*[-–—:]?\s*([IVX]+|\d+)\b'),
                ('ice', r'район\s+по\s+(?:толщине\s+стенки\s+льда|голол[её]ду)\s*[-–—:]?\s*([IVX]+|\d+)\b'),
            ]:
                match = re.search(pattern,value,re.I)
                if match:
                    district = ROMAN.get(match[1].upper(),match[1])
                    from .visual_corrections import corrected_reading
                    correction = corrected_reading(digest, page, span, f'project.{kind}_district')
                    if correction:
                        district = correction['normalized_value']
                        span = dict(span, config={**span.get('config', {}),
                                                  'visual_correction': correction})
                    add(f'project.{kind}_district',project,district,page,span,raw=match[0])
            match = re.search(r'на\s+стойках\s+(СВ\s*-?\s*(\d+)\s*-\s*(\d+(?:[.,]\d+)?))',value,re.I)
            if match and ('опор' in value.lower() or 'устанавливаем' in value.lower()):
                poles.append((f"СВ {match[2]}-{match[3].replace('.',',')}",page,span,match[0]))
            if 'СИП' in value.upper() and re.search(r'провод',value,re.I):
                add('conductor.kind','line:1','Провод',page,span)
                voltage = re.search(r'ВЛ\s*[-–]?\s*(0[.,]4|6|10)\s*к[ВB]',value,re.I)
                if voltage:
                    add('line.nominal_voltage_kv','line:1',voltage[1].replace(',','.'),page,span,raw=voltage[0])
        blocks = page.get('ocr',{}).get('blocks',[])
        page_text = ' '.join(b['text'] for b in blocks)
        is_plan = bool(re.search(r'план\s+трассы',page_text,re.I))
        if is_plan:
            anchors=[]
            for span in spans:
                label = re.search(r'(?:№[º°]?|N)\s*(\d+)\s*([ПP]\d+(?:-\d+)?)\b',span['text'],re.I)
                if label:
                    number, mark = label[1], label[2].upper().replace('P','П')
                    plan_labels[number].append((mark,page,span))
                    anchors.append((f'support:plan:{number}',span))
                legend = re.search(r'Одностоечная\s+промежуточная\s+опора\s+([ПP]\d+)',span['text'],re.I)
                if legend:
                    legends[legend[1].upper().replace('P','П')].append((page,span))
                existing = re.search(r'Сущ\.\s*(?:оп|on)\.?\s*№[º°]?\s*(\d+)',span['text'],re.I)
                if existing:
                    entity=f'support:existing:{existing[1]}'
                    add('support.object_kind',entity,'опора (сущест)',page,span)
                    add('support.existing_kind',entity,'опора (сущест)',page,span)
                    add('support.drawing_label',entity,f'№{existing[1]} (по ПД)',page,span)
                    anchors.append((entity,span))
            for span in spans:
                item=re.fullmatch(r'(ES\s*\d+|PA\s*\d+)\s*-\s*(\d+)',span['text'].strip(),re.I)
                if not item:
                    continue
                box=span['bbox_px']
                center=(box[0]+box[2])/2
                candidates=[(entity,label) for entity,label in anchors
                    if label['bbox_px'][0] <= center <= label['bbox_px'][2]
                    and label['bbox_px'][3] < (box[1]+box[3])/2
                    and box[1]-label['bbox_px'][3] <= 2.5*(label['bbox_px'][3]-label['bbox_px'][1])]
                if len(candidates)!=1:
                    continue
                entity,label=candidates[0]
                mark=re.sub(r'\s+','',item[1]).upper()
                quantity=int(item[2])
                key=(entity,mark,quantity)
                record=plan_bound_materials.setdefault(key,{'entity_id':entity,'mark':mark,
                    'quantity':quantity,'unit':'шт','status':'category_review_required',
                    'target_category':None,'evidence':[]})
                record['evidence'].append({'page':page['page'],'raw_label':label['text'],
                    'raw_item':span['text'],'label_bbox_px':label['bbox_px'],'item_bbox_px':box})
        if re.search(r'Ведомость\s+объемов\s+работ',page_text,re.I):
            for index, block in enumerate(blocks):
                key = None
                if re.fullmatch(r'Строительная\s+длина',block['text'],re.I):
                    key='length.route_km'
                elif re.match(r'Подвес\s+провода\s+СИП',block['text'],re.I):
                    key='length.wire_km'
                quantity = table_quantity(blocks,index) if key else None
                if quantity:
                    value, indices = quantity
                    span=next(s for s in spans if s['text']==block['text'])
                    proof=[_provenance(digest,page['page'],page,spans[i]) for i in indices]
                    add(key,'line:1',str(Decimal(value)/1000),page,span,
                        raw=' | '.join(blocks[i]['text'] for i in indices),provenance=proof)

    from .decision_rules import select_support_family
    poles, rejected_poles, family_action = select_support_family(digest, poles)
    logical_rows = reconstruct_engineering_rows(extracted, visual_corrections=visual_corrections)
    from .support_counts import enumerated_support_counts
    counts = enumerated_support_counts(plan_labels, logical_rows['rows'])
    for entity, count in counts.items():
        proof = [_provenance(digest, page['page'], page, span)
                 for _, page, span in count['labels']]
        for row in count['rows']:
            page = next(p for p in extracted['pages'] if p['page'] == row['page'])
            for index in row['block_indices']:
                proof.append(_provenance(digest, page['page'], page, _page_spans(page)[index]))
        _, page, span = count['labels'][0]
        add('support.object_count', entity, count['value'], page, span,
            raw=json.dumps(count['raw'], ensure_ascii=False, sort_keys=True), provenance=proof)

    for number, labels in plan_labels.items():
        entity=f'support:plan:{number}'
        for mark,page,span in labels:
            add('support.plan_mark',entity,mark,page,span)
            add('support.object_kind',entity,'опора',page,span)
            for legend_page,legend_span in legends.get(mark,[]):
                proof=(_provenance(digest,page['page'],page,span),
                       _provenance(digest,legend_page['page'],legend_page,legend_span))
                add('support.pole_count',entity,'1',page,span,provenance=proof)
                add('support.kind',entity,'Промежуточная',page,span,provenance=proof)
            for pole,pole_page,pole_span,raw in poles:
                add('support.pole_mark',entity,pole,pole_page,pole_span,raw=raw)

    # The customer permits «Прочее» only after a parent is established. Keep
    # literal plan marks there; never turn ES1500 into a catalogue product name.
    by_parent = defaultdict(list)
    for record in plan_bound_materials.values():
        by_parent[record['entity_id']].append(record)
    pages_by_number = {page['page']: page for page in extracted['pages']}
    narrative = extract_narrative_equipment(extracted)
    for equipment in narrative['items']:
        entity = equipment['parent_reference']
        if not entity or not re.search(r'на\s+концев\w*\s+опор', equipment['raw_text'], re.I):
            continue
        page = pages_by_number[equipment['page']]
        spans = _page_spans(page)
        proof = [_provenance(digest, page['page'], page, spans[index])
                 for index in equipment['block_indices']]
        # «Концевая» is retained as a competing reading, never converted to
        # «Анкерная». The legend alone cannot settle this engineering conflict.
        add('support.kind', entity, 'Концевая (конструктивный тип не подтверждён)',
            page, spans[equipment['block_indices'][0]], provenance=proof)
    from .narrative_equipment import resolved_equipment_quantities, _cabinet_identity
    equipment_quantities = resolved_equipment_quantities(extracted, narrative['items'], logical_rows['rows'])
    for equipment in narrative['items']:
        if equipment['parent_reference']:
            by_parent.setdefault(equipment['parent_reference'], [])
    for entity, records in sorted(by_parent.items()):
        quantities = defaultdict(set)
        for record in records:
            quantities[record['mark']].add(record['quantity'])
        if any(len(values) != 1 for values in quantities.values()):
            continue
        items = []
        proof = []
        evidence_page = None
        evidence_span = None
        for record in sorted(records, key=lambda item: item['mark']):
            items.append({'mark_raw': record['mark'], 'quantity': record['quantity'],
                          'unit': 'шт', 'category': None,
                          'raw_labels': sorted({e['raw_item'] for e in record['evidence']}),
                          'source_pages': sorted({e['page'] for e in record['evidence']})})
            for evidence in record['evidence']:
                page = pages_by_number[evidence['page']]
                for text_key, box_key in [('raw_item', 'item_bbox_px'), ('raw_label', 'label_bbox_px')]:
                    span = next(s for s in _page_spans(page)
                                if s['text'] == evidence[text_key] and s['bbox_px'] == evidence[box_key])
                    proof.append(_provenance(digest, page['page'], page, span))
                    evidence_page, evidence_span = page, span
        for equipment in narrative['items']:
            if equipment['parent_reference'] != entity:
                continue
            resolved = next((item for item in equipment_quantities.get(entity, [])
                             if item['identity'] == _cabinet_identity(equipment['mark_raw'])), None)
            items.append({'item_kind': 'narrative_equipment', 'mark_raw': equipment['mark_raw'],
                          'quantity': resolved['quantity'] if resolved else None,
                          'unit': resolved['unit'] if resolved else None, 'category': None,
                          'status': 'resolved' if resolved else 'quantity_review_required',
                          'raw_labels': [equipment['raw_text']],
                          'source_pages': sorted({equipment['page']} | {
                              row['page'] for row in resolved['quantity_rows']} if resolved else {equipment['page']})})
            if resolved:
                for quantity_row in resolved['quantity_rows']:
                    quantity_page = pages_by_number[quantity_row['page']]
                    quantity_spans = _page_spans(quantity_page)
                    for index in quantity_row['block_indices']:
                        source_span = dict(quantity_spans[index])
                        if resolved['visual_corrections']:
                            source_span['config'] = {**source_span.get('config', {}),
                                'visual_corrections': resolved['visual_corrections']}
                        proof.append(_provenance(digest, quantity_page['page'], quantity_page, source_span))
            equipment_page = pages_by_number[equipment['page']]
            equipment_spans = _page_spans(equipment_page)
            evidence_page, evidence_span = equipment_page, equipment_spans[equipment['block_indices'][0]]
            for block_index in equipment['block_indices']:
                proof.append(_provenance(digest, equipment_page['page'], equipment_page,
                                         equipment_spans[block_index]))
        value = json.dumps({'schema_version': '1.0.0', 'parent_entity_id': entity,
                            'items': items}, ensure_ascii=False, sort_keys=True)
        if evidence_page is None or evidence_span is None:
            continue
        add('support.other_materials', entity, value, evidence_page, evidence_span,
            raw=' | '.join(label for item in items for label in item['raw_labels']),
            provenance=proof)

    # Merge, never replace pre-existing candidates for the same semantic field.
    by_key = {(g.field_key,g.entity_hint):g for g in groups}
    for (key,entity), candidates in additions.items():
        previous=by_key.get((key,entity))
        all_candidates=tuple(previous.candidates if previous else ()) + tuple(candidates)
        by_key[key,entity]=resolve_fact_group(field_key=key,entity_hint=entity,
            candidates=all_candidates,rule_id=('completion.enumerated_support_counts.v1'
                if key=='support.object_count' else 'completion.explicit_evidence.v1'))
    llm_application = None
    if llm_suggestions is not None:
        from .llm_enrichment import candidate_groups_from_suggestions
        proposed, llm_application = candidate_groups_from_suggestions(
            extracted, llm_suggestions, project_entity_id=project)
        llm_application['preserved_existing'] = []
        for group in proposed:
            key = (group.field_key, group.entity_hint)
            previous = by_key.get(key)
            if previous and previous.resolution_status in {'selected', 'conflict'}:
                llm_application['preserved_existing'].append(group.field_key)
                continue
            candidates = tuple(previous.candidates if previous else ()) + group.candidates
            by_key[key] = resolve_fact_group(field_key=group.field_key, entity_hint=group.entity_hint,
                candidates=candidates, rule_id='llm.verbatim_project_text.v1')
    proof=Provenance(digest,None,None,'metadata','AIS_KS',{
        'source_field':'object_code','source_record_id':metadata['source_record_id'],
        'source_metadata_sha256':metadata['source_metadata_sha256'],
        'object_id':metadata['object_id'],'pd_id':metadata['pd_id'],
    },None)
    candidate=Candidate(metadata['object_code'],metadata['object_code'],None,
        'object_code','metadata',(proof,),None,None)
    by_key['project.object_code',project]=FactGroup('project.object_code',project,(candidate,),
        'selected',rule_id='completion.validated_metadata_identity.v1',selected_candidate_index=0)
    ordinal_proof = Provenance(digest, None, None, 'metadata', 'AI36CompletionPlanner', {
        'rule_id': 'completion.single_project_export_ordinal.v1', 'object_id': metadata['object_id'],
        'pd_id': metadata['pd_id'], 'source_metadata_sha256': metadata['source_metadata_sha256'],
        'meaning': 'export sequence for this one-project workbook, not an AIS or PDF field'}, None)
    ordinal = Candidate(1, 1, None, 'export_ordinal', 'metadata', (ordinal_proof,), None, None)
    by_key['project.export_ordinal',project] = FactGroup('project.export_ordinal',project,(ordinal,),
        'selected',rule_id='completion.single_project_export_ordinal.v1',selected_candidate_index=0)
    context=decision_context_for_document(digest,evidence_pages=[p['page'] for p in extracted['pages'] if _page_spans(p)])
    facts=build_structured_facts(extracted,by_key.values(),project_metadata=metadata,customer_decision_context=context)
    require_valid('structured_facts',facts)
    sheet_profile=profile['sheets'][sheet]
    row=int(sheet_profile['body_start_row'])
    paths=sheet_profile['header_paths']
    bindings=[]
    row_entities={sheet:{}}
    row_descriptions=[]
    lookup={(f['field_key'],f['entity_id']):f for f in facts['facts']}
    def bind(key,entity,column,target_row,role):
        fact=lookup.get((key,entity))
        if not fact or fact['status'] not in {'present','derived'}:
            return
        cell=f'{column}{target_row}'
        if cell not in sheet_profile['allowed_write_cells']:
            raise ValueError('Automatic rows exceed the registered blank capacity')
        bindings.append({'fact_id':fact['fact_id'],'entity_id':entity,'sheet':sheet,
            'cell':cell,'row':target_row,'row_role':role,'semantic_header_path':paths[column]})
    for field,column in [('project.export_ordinal','A'),('project.full_title','B'),('project.branch','C'),('project.department','D'),
                         ('project.object_code','E'),('project.technical_solutions','H'),
                         ('project.supply_chain','J'),
                         ('project.voltage_level_kv','K'),('project.ice_district','L'),
                         ('project.wind_district','M'),('project.ice_district','AT'),
                         ('project.wind_district','AU')]:
        if column in paths:
            bind(field,project,column,row,'line_header')
    for field,column in [('line.existing_kind','I'),('line.kind','N'),('line.name','O'),
                         ('line.nominal_voltage_kv','AA')]:
        bind(field,'line:1',column,row,'line_header')
    row_descriptions.append({'row':row,'entity_id':'line:1','description':'Линия / шапка проекта'})
    support_entities=sorted({entity for key,entity in lookup if key=='support.object_kind'},
                           key=lambda e: (':plan:' in e,int(e.rsplit(':',1)[1])))
    for entity in support_entities:
        # Single OCR reads cannot create a support row.
        identity=lookup['support.object_kind',entity]
        if identity['status']!='present':
            continue
        row+=1
        row_entities[sheet][str(row)]=entity
        row_descriptions.append({'row':row,'entity_id':entity,
            'description':('Существующая опора по ПД' if ':existing:' in entity else 'Новая опора, локальный номер на плане')})
        for field,column in [('support.existing_kind','I'),('support.object_kind','N'),('support.drawing_label','O'),
                             ('support.plan_mark','P'),('support.object_count','Q'),('support.pole_count','T'),
                             ('support.pole_mark','U'),('support.kind','V')]:
            bind(field,entity,column,row,'support')
        for column, header in paths.items():
            if header.strip().casefold() == 'прочее':
                bind('support.other_materials',entity,column,row,'support')
    row+=1
    row_descriptions.append({'row':row,'entity_id':'line:1','description':'Провод'})
    for field,column in [('conductor.kind','N'),('conductor.mark','P'),
                         ('line.nominal_voltage_kv','AA'),('length.route_km','AB'),('length.wire_km','AC')]:
        bind(field,'line:1',column,row,'conductor')
    # Site-wide climate facts remain project facts, not new support readings.
    # Preserve the project's provenance and never inherit a conflicting value.
    for description in row_descriptions[1:]:
        for field, column in [('project.wind_district', 'AU'), ('project.ice_district', 'AT')]:
            bind(field, project, column, description['row'], 'project_context')
    questions=[]  # Current questions are derived after mapping, never a static checklist.
    engineering = extract_engineering_items(extracted)
    engineering['items'].extend(narrative['items'])
    engineering['issues'].extend(narrative['issues'])
    logical = logical_rows
    report={'status':'customer_review_required','sheet':sheet,'rows':row_descriptions,
            'questions':questions,'unbound_materials':facts['unbound_components'],
            'plan_bound_materials':list(plan_bound_materials.values()),
            'engineering_items':engineering['items'],'engineering_issues':engineering['issues'],
            'parser_diagnostics_archive':engineering.get('diagnostics',[]),
            'logical_engineering_rows':logical['rows'],'logical_engineering_issues':logical['issues'],
            'source_document_sha256':digest,'policy':'confirmed_only_no_operational_crosswalk'}
    if llm_suggestions is not None:
        report['llm_suggestions'] = llm_suggestions
        report['llm_application'] = llm_application
    if family_action:
        family_action['fact_ids'] = [f['fact_id'] for f in facts['facts'] if f['field_key']=='support.pole_mark'
                                     and f['entity_id'].startswith('support:plan:')]
        report['rule_actions'] = [family_action]
    report['unselected_support_family_evidence'] = [
        {'mark':mark, 'page':page['page'], 'raw_text':span['text'], 'raw_value':raw}
        for mark,page,span,raw in rejected_poles]
    binding_payload = {'bindings':bindings,'row_entities':row_entities}
    from .mapping import map_structured_facts
    from .cell_coverage import explain_cell_coverage
    from .compliance_review import finalize_review
    mapped = map_structured_facts(facts, profile, bindings=bindings, row_entities=row_entities)
    report['cell_coverage'] = explain_cell_coverage(facts, binding_payload, report, profile, mapped)
    finalize_review(facts, report, mapped)
    return facts,binding_payload,report


def write_review_workbook(path, review):
    """Separate human-review book; never alter the registered template sheets."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    book=Workbook()
    sections=[]
    empty_reasons={
        'Материалы плана':'Поопорные привязки материалов не доказаны; агрегаты не распределялись.',
        'Общие спецификации':'Сырьевые компоненты не выделены этим проходом; это не отсутствие материалов в ПД.',
        'Числовая проверка':'Автоматическая числовая перепроверка не запускалась; локальные визуальные правки — на листе «Проверка источников».',
        'Координаты PDF':'Координатные пары не распознаны; CRS и оси не предполагались.',
        'Противоречия PDF':'Этот разборщик не выделил противоречий; нерешённые вопросы остаются на листе «Вопросы».',
        'Позиции таблиц PDF':'Строки таблиц не реконструированы; сырые данные сохранены в «Разбор PDF» и «Общие спецификации».',
    }
    def table(name, headers, rows, widths):
        rows=list(rows)
        reason=empty_reasons.get(name,'Записи не сформированы в этом проходе; это не доказательство отсутствия сведений в ПД.')
        sections.append((name,len(rows),'Записи сохранены; статус каждой записи указан отдельно.' if rows else reason))
        if not rows:
            rows=[['Не сформировано',reason]+[None]*(len(headers)-2)]
        sheet=book.active if name=='Вопросы' else book.create_sheet(name)
        assert sheet is not None
        sheet.title=name
        sheet.append(headers)
        for row in rows:
            sheet.append(row)
        for row in sheet:
            for cell in row:
                if isinstance(cell.value,str):
                    cell.data_type='s'
                cell.alignment=Alignment(vertical='top',wrap_text=True)
        for cell in sheet[1]:
            cell.font=Font(bold=True,color='FFFFFF')
            cell.fill=PatternFill('solid',fgColor='234E70')
        for index,width in enumerate(widths,1):
            sheet.column_dimensions[get_column_letter(index)].width=width
        sheet.freeze_panes='A2'
        sheet.auto_filter.ref=sheet.dimensions
        return sheet
    table('Вопросы',['Ячейки','Вопрос заказчику','Источник'],
          [(q['cells'],q['question'],str(q.get('sources',q.get('metadata_field')))) for q in review['questions']],
          [20,100,30])
    table('Технические задачи',['Область / ячейки','Тип','Статус','Задача разработчику','Источники'],
          [(item.get('cells','строка не создана'),item['type'],item['status'],item['question'],
            str(item.get('sources',item.get('evidence_refs',[]))))
           for item in review.get('review_items',[]) if item['owner']=='developer'],[30,25,18,110,45])
    table('Строки',['Строка Excel','Сущность','Описание'],
          [(r['row'],r['entity_id'],r['description']) for r in review['rows']],[18,35,75])
    table('Материалы плана',['Опора по ПД','Сырая марка','Количество','Страницы PDF','Прочитано','Статус'],
          [(r['entity_id'],r['mark'],r['quantity'],', '.join(str(e['page']) for e in r['evidence']),
            ' / '.join(e.get('raw_item', e.get('raw_text', e.get('mark_raw', ''))) for e in r['evidence']),
            next((item['status'] for item in review.get('material_resolution', [])
                  if item.get('parent_entity_id')==r['entity_id'] and item.get('mark')==r['mark']),
                 'Привязка сохранена; классификация/слот отдельно не разрешены'))
           for r in review['plan_bound_materials']],[30,20,15,20,40,75])
    table('Проверка ячеек',['Ячейка','Заголовок','Сущность','Статус','Причина / факт'],
          [(r['cell'],r['header'],r['entity_id'],r['status'],r.get('reason') or r.get('fact_id'))
           for r in review['cell_coverage']],[15,60,30,18,85])
    table('Общие спецификации',['Страница','Область','Исходная строка','Статус'],
          [(r['source_page'],r['unbound_reason'],str(row.get('values',{})),
            'Агрегат / типовая схема, не распределено по опорам')
           for r in review['unbound_materials'] for row in r.get('raw_rows',[])]+
          [(r.get('source_page'),r.get('unbound_reason'),json.dumps(evidence,ensure_ascii=False),
            'Сырой компонент / блок, не реконструированная строка; не распределено по опорам')
           for r in review['unbound_materials'] if not r.get('raw_rows')
           for evidence in (r.get('evidence') or [r])],[15,45,100,65])
    table('Разбор PDF',['Страница PDF','Вид записи','Область','Родитель','Марка из источника',
                       'Количество из источника','Ед. изм.','Статус','Исходная строка','Блоки OCR','Все количества'],
          [(r['page'],r['item_kind'],r['scope'],r['parent_reference'],r['mark_raw'],
            r['quantity_raw'],r['unit_raw'],r['status'],r['raw_text'],str(r['block_indices']),
            json.dumps(r.get('quantity_evidence',[]),ensure_ascii=False))
           for r in review.get('engineering_items',[])],[18,25,25,30,30,20,15,30,110,30,85])
    table('Координаты PDF',['Страница PDF','Родитель','X как в PDF','Y как в PDF','CRS','Статус','Блоки OCR'],
          [(r['page'],r['parent_reference'],r['x_raw'],r['y_raw'],r['crs'],r['status'],str(r['block_indices']))
           for r in review.get('engineering_items',[]) if r['item_kind']=='coordinate_pair'],
          [18,30,25,25,20,30,30])
    table('Противоречия PDF',['Код','Наименование','Доказательства'],
          [(r['code'],r.get('raw_label'),json.dumps(r.get('evidence',r),ensure_ascii=False))
           for r in review.get('engineering_issues',[])],[30,70,120])
    table('Позиции таблиц PDF',['Страница PDF','Вид','Область','Наименование','Обозначение / материал',
                              'Количество сырое','Единица','Статус','Блоки OCR','Количество по категориям','Исходный текст','Проверенное количество'],
          [(r['page'],r['item_kind'],r['scope'],r['description_raw'],r['mark_raw'],
            r['quantity_raw'],r['unit_raw'],r['status'],str(r['block_indices']),
            json.dumps(r['quantity_evidence'],ensure_ascii=False),r['raw_text'],r.get('verified_quantity_raw'))
           for r in review.get('logical_engineering_rows',[])],[18,25,25,90,70,18,18,25,30,100,110,25])
    table('Числовая проверка',['Страница','Bbox','Варианты источника','Проверенное чтение','Попытки'],
          [(r['page'],str(r['bbox_px']),str(r['candidates']),r['selected_value'],
            json.dumps([{'output':a['output'],'preprocess':a['preprocess'],'image':a['image']} for a in r['attempts']],ensure_ascii=False))
           for r in review.get('numeric_verifications',[])],[18,35,30,25,110])
    discovery=review.get('discovery')
    if discovery:
        table('Сущности LLM',['Тип','Локальная метка (не эксплуатационный №)','Поле','Дословное значение','Роль','Источники'],
              [(i['entity_type'],i['entity_label'],i['field_key'],i['raw_value'],i['existing'],', '.join(i['evidence_refs']))
               for i in discovery['items']],[18,40,35,90,20,65])
        table('Отклонено discovery',['Причина','Исходное предложение, не факт'],
              [(r['reason'],json.dumps(r['item'],ensure_ascii=False)) for r in discovery['rejected_items']],[55,130])
    local=discovery.get('local_review') if discovery else None
    if local:
        table('Локальные исправления',['Исходный proposal SHA256','Исправленное предложение (не новый LLM-ответ)','Основание'],
              [(r['original_item_sha256'],json.dumps(r['item'],ensure_ascii=False),r['reason'])
               for r in local['corrections']],[65,120,110])
        table('Выбор источника',['Поле','Дословное значение','Источники','Основание; не решение заказчика'],
              [(r['field_key'],r['raw_value'],', '.join(r['evidence_refs']),r['reason'])
               for r in local['selections']],[35,110,60,110])
        table('Архив вопросов',['Исходный вопрос','Решение','Причина изменения','Источники'],
              [(r['question'],r['disposition'],r['reason'],', '.join(r['evidence_refs']))
               for r in review.get('question_archive',[])],[110,20,110,70])
        table('Проверка источников',['Страница','Источник','OCR до проверки','Дословное чтение изображения','Bbox','Provenance'],
              [(r['page'],r['evidence_id'],r['config'].get('previous_ocr'),r['text'],str(r['bbox_px']),
                json.dumps(r['config'],ensure_ascii=False))
               for r in discovery.get('supplemental_evidence',[])
               if r['config'].get('review_kind')=='source_correction'],[18,50,80,95,40,110])
    elif review.get('question_archive'):
        table('Архив вопросов',['Исходный вопрос','Решение','Причина изменения','Источники'],
              [(r['question'],r['disposition'],r['reason'],', '.join(r['evidence_refs']))
               for r in review['question_archive']],[110,20,110,70])
    semantics = review.get('engineering_semantics')
    if semantics:
        table('Материалы LLM',['Марка (сырая)','Описание','Единица','Количество (сырое)','Scope','Родитель-кандидат','Категория-кандидат','Источники'],
              [(i['mark_raw'],i['description_raw'],i['unit_raw'],i['quantity_raw'],i['scope'],
                i['parent_entity_id'],i['category'],', '.join(i['evidence_refs']))
               for i in semantics['items']],[30,85,15,20,25,30,25,60])
        table('Отклонённые LLM',['Номер позиции','Причина отклонения','Исходное предложение (не факт)'],
              [(r['item_index'],r['reason'],json.dumps(r['proposal'],ensure_ascii=False))
               for r in semantics.get('rejected_items',[])],[20,40,120])
        table('Вопросы материалов',['Вопрос/диагностика','Источники'],
              [(r['question'],', '.join(r['evidence_refs'])) for r in semantics.get('questions',[])],[110,60])
        table('Привязка материалов',['Марка','Подтверждённый родитель','Количество с плана','Категория','Статус','Позиции LLM'],
              [(r['mark'],r.get('parent_entity_id'),r.get('quantity'),r.get('category'),r['status'],str(r.get('item_indices',[])))
               for r in review.get('material_resolution',[])],[30,35,25,25,35,30])
    suggestions = review.get('llm_suggestions', {})
    if suggestions:
        application = review.get('llm_application', {})
        accepted = {r['suggestion_index']:r for r in application.get('accepted', [])}
        rejected = {r['suggestion_index']:r['reason'] for r in application.get('rejected', [])}
        preserved = set(application.get('preserved_existing', []))
        table('LLM-разбор',['Поле','Вид предложения','Дословное значение','Уверенность','Источники','Решение','Обоснование модели'],
              [(s['field_key'],s['kind'],s['raw_value'],s['uncertainty'],', '.join(s['evidence_refs']),
                ('existing_fact_preserved' if s['field_key'] in preserved and i in accepted
                 else 'candidate_only' if i in accepted else rejected.get(i,'review_required')),s['rationale'])
               for i,s in enumerate(suggestions.get('suggestions',[]))],[30,25,90,20,45,35,90])
        table('LLM-вопросы',['Вопрос','Источники'],
              [(q['question'],', '.join(q['evidence_refs'])) for q in suggestions.get('unresolved_questions',[])],[100,60])
    table('Покрытие разделов',['Раздел','Исходных записей','Статус / ограничение'],list(sections),[40,22,120])
    with path.open('xb') as stream:
        book.save(stream)
