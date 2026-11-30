"""Dynamic single-primary-line planner consuming validated LLM discovery.

No Havan page numbers, product classifiers, counts, CRS or dates are inferred.
Uncorroborated identities remain in review instead of creating worksheet rows.
"""
from collections import defaultdict
from dataclasses import replace
from decimal import Decimal
import json
import re

from .contracts import Candidate, FactGroup, Provenance
from .decision_rules import decision_context_for_document
from .discovery import records_for_discovery, validate_discovery, text
from .conductor_scope import NON_MAIN_WIRE, POLICY as CONDUCTOR_SCOPE_POLICY, review_conductor_scope
from .engineering_items import extract_engineering_items
from .logical_engineering_rows import reconstruct_engineering_rows
from .rules import resolve_fact_group
from .local_review import (apply_local_selections, reviewed_questions,
                           PROJECT_COLUMNS, LINE_COLUMNS, SUPPORT_COLUMNS, CONDUCTOR_COLUMNS)
from .sheet_layouts import SHEET_ROW_PLANS
from .structured_facts import build_structured_facts
from .support_identity import (LineWriteGuard, agrees_with_circuit, circuit_marks,
                               proven_circuit, reviewed_route_supports, support_document_section,
                               support_circuit_marks, support_local_source, support_number,
                               support_record_marks, support_source_entity, wrapped_ktp_support_refs)
from .validation import require_valid


def prepare_generic_completion(extracted, metadata, profile, *, sheet, discovery, llm_suggestions=None, visual_corrections=(), verified_plan_bindings=None, standard_applications=()):
    if sheet not in SHEET_ROW_PLANS:
        raise ValueError('Generic discovery supports the registered overhead-line sheets only')
    if discovery is None:
        raise ValueError('Generic completion requires validated LLM discovery')
    valid=validate_discovery(extracted,discovery)
    if not any(i['entity_type']=='line' for i in valid['items']):
        raise ValueError('LLM discovery did not establish a primary line')
    digest=extracted['document']['sha256']
    project=(f"project:{metadata['object_id']}:pd:{metadata['pd_id']}" if metadata is not None
             else f'project:doc:{digest}')
    records={r['evidence_id']:r for r in records_for_discovery(extracted)}
    records.update({r['evidence_id']:r for r in discovery.get('supplemental_evidence',[])})
    pages={p['page']:p for p in extracted['pages']}
    candidates=defaultdict(list)
    labels={}
    roles=defaultdict(set)
    logical = reconstruct_engineering_rows(extracted, visual_corrections=visual_corrections)
    proposals=[(item,None) for item in valid['items']]
    proposals.extend((r['item'],r) for r in valid['local_corrections'])
    line_names = [item['raw_value'] for item, _ in proposals if item['field_key'] == 'line.name']
    primary = proven_circuit(set().union(*(circuit_marks(name) for name in line_names)))
    reviewed_route = reviewed_route_supports(extracted, records, primary, verified_plan_bindings)
    guard = LineWriteGuard(records, line_names)
    proposals,conductor_scope,conductor_admitted=review_conductor_scope(
        proposals,records,logical['rows'],guard)
    section = (support_document_section(records, (item for item, _ in proposals if item['field_key'] == 'line.name'))
               if len({text(name).casefold() for name in line_names}) == 1 and not primary else {})
    section_supports = {}
    support_sources = defaultdict(dict)

    for item, _ in proposals:
        if item['field_key'] != 'support.drawing_label':
            continue
        number = support_number(item['entity_label'])
        refs = item['evidence_refs']
        for ref in refs:
            marks = support_record_marks(records[ref], number, primary)
            if marks:
                support_sources[number][ref] = marks

    proofs: dict[str, dict] = {}
    source_refs = defaultdict(set)
    scoped_out=[{**entry, 'labels':['conductor.mark']} for entry in conductor_scope
                if 'line_scope' in entry]
    for item,correction in proposals:
        kind,key=item['entity_type'],item['field_key']
        route_proof = {}
        entity=project if kind=='project' else 'line:1'
        if kind == 'line' and key != 'conductor.mark' and (scope := guard.blocker(item['evidence_refs'])):
            scoped_out.append({'labels':[key], 'item':item, 'reason':'line_identity_'+scope,
                               'line_scope':scope})
            continue
        if key == 'length.wire_km' and any(NON_MAIN_WIRE.search(line)
                for ref in item['evidence_refs'] for line in records[ref]['text'].splitlines()
                if re.search(r'(?<![\w.,])' + re.escape(item['raw_value']) + r'\s*' + re.escape(item['unit']) + r'\b', line)):
            scoped_out.append({'labels':[key], 'item':item, 'reason':'installed_wire_length_role_unproven'})
            continue
        if kind=='support':
            number=support_number(item['entity_label'])
            refs = item['evidence_refs']
            marks_by_ref = {ref: support_record_marks(records[ref], number, primary) for ref in refs}
            plan_refs = {ref: reviewed_route[ref] for ref in refs if ref in reviewed_route
                         and key == 'support.drawing_label' and support_number(records[ref]['text']) == number}
            for ref in plan_refs:
                marks_by_ref[ref].add(primary)
            primary_refs = {ref for ref, marks in marks_by_ref.items()
                            if primary and proven_circuit(marks) == primary}
            # Every source in a multi-source proposal needs its own attachment.
            # A correct citation must not launder a bare or foreign one.
            if primary is not None and primary_refs and all(ref in primary_refs or (
                    bool(marks) and all(mark[2:] == primary[2:] and agrees_with_circuit(mark, primary)
                                        for mark in marks)
                    and any(records[ref]['page'] == records[anchor]['page'] for anchor in primary_refs))
                    for ref, marks in marks_by_ref.items()):
                entity = f'support:{digest[:12]}:local:{number}'
                route_proof = plan_refs
                if key == 'support.drawing_label':
                    proof = proofs.setdefault(entity, {'line_id': 'line:1', 'circuit': primary,
                                                       'evidence_refs': []})
                    proof['evidence_refs'] = sorted(set(proof['evidence_refs']) | set(refs))
            elif len({section[ref][0] for ref in refs if ref in section}) == 1 and all(
                    ref in section and section[ref][1] == number for ref in refs):
                entity = f'support:{digest[:12]}:local:{number}'
                if key == 'support.drawing_label':
                    section_supports[entity] = section[refs[0]][0]
            elif len(refs) == 1 and support_local_source(records[refs[0]], number):
                entity = support_source_entity(digest, refs, number)
            elif key == 'support.drawing_label':
                # Keep the quotation even if no individual source can carry
                # this proposal as a confirmed identity.
                entity = support_source_entity(digest, refs, number)
            else:
                scoped_out.append({'labels': [item['entity_label']], 'item': item,
                                   'reason': 'support_identity_not_established'})
                continue
            roles[entity].add(item['existing'])
            labels.setdefault(entity,[]).append(item['entity_label'])
            if key == 'support.drawing_label':
                source_refs[entity].update(ref for ref in refs if support_local_source(records[ref], number))
        proof=[]
        review_config=({'origin':'local_review_of_llm_proposal',
                       'reviewer':discovery['local_review']['reviewer'],
                       'original_item_sha256':correction['original_item_sha256'],
                       'correction_reason':correction['reason']} if correction else {})
        for ref in item['evidence_refs']:
            record=records[ref];page=pages[record['page']]
            proof.append(Provenance(digest,record['page'],tuple(record['bbox_px']) if record['bbox_px'] else None,
                'visual_interpretation' if record['source']=='visual_review' else
                ('direct_text' if record['source']=='native_text' else 'ocr'),
                record.get('engine') or ('PyMuPDF' if record['source']=='native_text' else page['ocr']['engine']),
                {'evidence_id':ref,'llm_provider':discovery['provider'],'llm_model':discovery['model'],
                 'source_config':record.get('config',{}),'rule_id':'llm.literal_discovery.v1',**review_config,
                 **({'reviewed_support_route': route_proof[ref]} if ref in route_proof else {})},
                page['render']['dpi']))
        raw=item['raw_value']; value=text(raw);unit=item['unit']
        if key.startswith('length.'):
            value=str(Decimal(raw.replace(',','.'))/(1000 if unit.lower().rstrip('.') in {'м','m'} else 1))
            unit='km'
        elif key=='line.nominal_voltage_kv':
            value=str(Decimal(raw.replace(',','.')));unit='kV'
        elif key=='support.pole_count':
            value=int(raw);unit='шт'
        elif key=='support.drawing_label':
            value=f"№{support_number(item['entity_label'])}"
        candidate=Candidate(raw,value,unit,key.replace('.','_'),'document_text',tuple(proof),None,None)
        candidates[key,entity].append(candidate)
        if kind=='line':
            candidates['line.kind',entity].append(Candidate(raw,'Линия',None,'line_kind','document_text',tuple(proof),None,None))
        elif kind=='support' and key=='support.drawing_label':
            candidates['support.object_kind',entity].append(Candidate(raw,'опора',None,'support_kind','document_text',tuple(proof),None,None))
            if item['existing']=='existing':
                candidates['support.existing_kind',entity].append(Candidate(raw,'опора (сущест)',None,'support_kind','document_text',tuple(proof),None,None))
    if llm_suggestions:
        from .llm_enrichment import candidate_groups_from_suggestions
        extra,application=candidate_groups_from_suggestions(extracted,llm_suggestions,project_entity_id=project)
        for group in extra:
            candidates[group.field_key,group.entity_hint].extend(group.candidates)
    else:
        application={}
    if ('project.full_title',project) not in candidates:
        from .approval_title import approval_title
        if title := approval_title(extracted, records):
            candidates['project.full_title',project].append(title)
    groups=[resolve_fact_group(field_key=key,entity_hint=entity,candidates=values,
                               rule_id='llm.literal_discovery.v1')
            for (key,entity),values in sorted(candidates.items())]
    groups=apply_local_selections(groups,discovery.get('local_review'))
    # Repeated, distinct clauses can corroborate a local label and its
    # apposed circuit even when OCR read all of them on the same sheet.
    # This does not raise confidence in any dimensions, materials or counts.
    corroborated = {entity for entity, proof in proofs.items()
                    if len({text(records[ref]['text']) for ref in proof['evidence_refs']
                            if any(mark[-1] for mark in support_sources[entity.rsplit(':', 1)[-1]].get(ref, ()))}) >= 2}
    groups = [replace(group, resolution_status='selected', selected_candidate_index=0,
                      rule_id='support.repeated_circuit_label.v1')
              if (group.entity_hint in corroborated and group.resolution_status == 'review_required'
                  and group.field_key in {'support.drawing_label', 'support.object_kind', 'support.existing_kind'}
                  and len({c.normalized_value for c in group.candidates}) == 1) else group
              for group in groups]
    # Source identity is metadata, not a model-invented project field. A local
    # PDF without AIS metadata keeps the project provisional and writes no
    # object code; the document hash is the only identity available.
    if metadata is not None:
        proof=Provenance(digest,None,None,'metadata','AIS_KS',{
            'source_field':'object_code','source_record_id':metadata['source_record_id'],
            'source_metadata_sha256':metadata['source_metadata_sha256']},None)
        value=metadata['object_code']
        groups.append(FactGroup('project.object_code',project,
            (Candidate(value,value,None,'object_code','metadata',(proof,),None,None),),
            'selected',rule_id='completion.validated_metadata_identity.v1',selected_candidate_index=0))
    confirmed = {group.entity_hint for group in groups if group.field_key == 'support.drawing_label'
                 and group.resolution_status == 'selected'
                 and len(roles[group.entity_hint] - {'unknown'}) <= 1}
    proofs = {entity: proof for entity, proof in proofs.items() if entity in confirmed}
    confirmed_sources = {entity: sorted(source_refs[entity]) for entity in confirmed if source_refs[entity]}
    wrapped_proofs = {}
    for entity, proof in proofs.items():
        number = entity.rsplit(':', 1)[-1]
        circuit = proof['circuit']
        if not any(records[ref]['source'] == 'native_text'
                   and support_circuit_marks(records[ref]['text'], number) == {circuit}
                   and circuit_marks(records[ref]['text']) == {circuit}
                   for ref in proof['evidence_refs']):
            continue
        wrapped = wrapped_ktp_support_refs(records, number, circuit)
        if wrapped and not any(wrapped.keys() & refs for other, refs in source_refs.items() if other != entity):
            wrapped_proofs[entity] = wrapped
            confirmed_sources[entity] = sorted(set(confirmed_sources[entity]) | wrapped.keys())
    facts=build_structured_facts(extracted,groups,project_metadata=metadata,
        support_parents={entity: proof['line_id'] for entity, proof in proofs.items()},
        customer_decision_context=decision_context_for_document(digest,evidence_pages=sorted(pages)))
    require_valid('structured_facts',facts)
    lookup={(f['field_key'],f['entity_id']):f for f in facts['facts']}
    plan = SHEET_ROW_PLANS[sheet]
    sheet_profile=profile['sheets'][sheet];row=int(plan.get('project_row', sheet_profile['body_start_row']))
    paths=sheet_profile['header_paths'];allowed=set(sheet_profile['allowed_write_cells'])
    bindings=[];row_entities={sheet:{}};rows=[]
    # ВЛ-6-10кВ merges column N ("Объект") across all support groups, so only
    # the first group can carry that label; the remaining group cells are not
    # writable targets and are reported instead of failing the whole plan.
    skip_merged = bool(plan.get('skip_merged_cells'))
    skipped=[]
    def bind(key,entity,column,number,role):
        fact=lookup.get((key,entity))
        if not fact:
            return
        cell=f'{column}{number}'
        if cell not in allowed:
            if skip_merged:
                skipped.append({'entity_id':entity,'field_key':key,'cell':cell,
                                'reason':'cell_is_merged_into_another_group'})
                return
            raise ValueError('Discovered rows exceed registered template capacity')
        bindings.append({'fact_id':fact['fact_id'],'entity_id':entity,'sheet':sheet,'cell':cell,
                         'semantic_header_path':paths[column],'row_role':role})
    for key,col in PROJECT_COLUMNS.items():
        bind(key,project,col,row,'line_header')
    for key,col in LINE_COLUMNS.items():
        bind(key,'line:1',col,row,'line_header')
    rows.append({'row':row,'entity_id':'line:1','description':'Основная линия / проект, LLM discovery'})
    unresolved=scoped_out
    def support_order(entity):
        # The first support rows describe the existing source object; new
        # supports follow. Sorting only by the local plan number swaps them
        # whenever the existing support has the higher number (e.g. №44 vs №1).
        role = roles.get(entity, set()) - {'unknown'}
        priority = 0 if 'existing' in role else 1 if role == {'new'} else 2
        return (priority, tuple(map(int, entity.rsplit(':',1)[1].split('/'))), entity)
    anchors = plan.get('support_rows')
    if anchors is None:
        sequential = sorted(int(cell[1:]) for cell in allowed if re.fullmatch(r'O[0-9]+', cell)
                            and int(cell[1:]) > row and f'N{cell[1:]}' in allowed
                            and f'P{cell[1:]}' in allowed)
        anchors = sequential[:-1]
    available = iter(anchors)
    for entity in sorted(labels,key=support_order):
        identity=lookup.get(('support.object_kind',entity))
        role_conflict=len(roles[entity]-{'unknown'})>1
        if (entity not in proofs and entity not in section_supports) or not identity or identity['status']!='present' or role_conflict:
            # A missing row is not a missing object: the entity and its
            # confirmed facts already exist in the fact table regardless of
            # whether a technical Excel row was allocated below.
            unresolved.append({'entity_id':entity,'labels':sorted(set(labels[entity])),
                               'row':None,'facts_preserved':bool(identity),
                               'role_conflict':role_conflict,
                               'reason': ('support_parent_line_unproven' if entity in confirmed_sources
                                          else 'identity_not_corroborated_or_conflicting_role')})
            continue
        slot = next(available, None)
        if slot is None:
            unresolved.append({'entity_id':entity,'labels':sorted(set(labels[entity])),
                               'row':None,'facts_preserved':True,
                               'reason':'ROW_CAPACITY_EXCEEDED'})
            continue
        row = int(slot)
        row_entities[sheet][str(row)]=entity
        rows.append({'row':row,'entity_id':entity,'description':'Опора по ПД: '+sorted(set(labels[entity]))[0]})
        for key,col in SUPPORT_COLUMNS.items():
            bind(key,entity,col,row,'support')
    if plan.get('conductor_row') is not None:
        row=int(plan['conductor_row'])
    else:
        row+=1
    rows.append({'row':row,'entity_id':'line:1','description':'Провод основной линии'})
    for key,col in CONDUCTOR_COLUMNS.items():
        bind(key,'line:1',col,row,'conductor')
    engineering=extract_engineering_items(extracted)
    # Replace overlapping spatial fragments with their source-grounded logical row.
    engineering['items'] = [item for item in engineering['items'] if not any(
        row['page'] == item['page'] and set(row['block_indices']) & set(item['block_indices'])
        for row in logical['rows'])] + logical['rows']
    questions,question_archive=reviewed_questions(discovery,records,rows,sheet_profile)
    questions.extend({'cells':'строка не создана','question':r['reason']+': '+', '.join(r['labels']),'sources':[]}
                     for r in unresolved)
    report={'status':'customer_review_required','scope':'LLM discovery / single-primary-line pilot',
        'sheet':sheet,'rows':rows,'skipped_bindings':skipped,'questions':questions,'unbound_materials':facts['unbound_components'],
        'plan_bound_materials':[],'engineering_items':engineering['items'],'engineering_issues':engineering['issues'],
        'parser_diagnostics_archive':engineering.get('diagnostics',[]),
        'logical_engineering_rows':logical['rows'], 'logical_engineering_issues':logical['issues'],
        'conductor_scope_review':{'field_key':'conductor.mark','policy':CONDUCTOR_SCOPE_POLICY,
                                  'excluded':conductor_scope,'admitted':conductor_admitted},
        'discovery':discovery,'support_parent_proofs':proofs,'confirmed_support_sources':confirmed_sources,
        'support_section_refs': {entity: ref for entity, ref in section_supports.items() if entity in confirmed},
        'unresolved_identities':unresolved,'question_archive':question_archive,
        'llm_suggestions':llm_suggestions or {},'llm_application':application}
    if wrapped_proofs:
        report['support_wrapped_circuit_proofs'] = wrapped_proofs
    from .generic_materials import add_plan_materials, add_text_table_materials
    binding_payload = {'bindings':bindings,'row_entities':row_entities}
    from .support_ledger_tables import collect_support_ledger_tables
    # A table's voltage class scopes its rows but does not establish that
    # an existing support with the same local number is on the same feeder.
    # Retain the complete table evidence even before such a join is proven.
    report['support_ledger_tables'] = collect_support_ledger_tables(extracted)
    from .apparatus_ledger_tables import (apply_apparatus_ledger_equipment,
                                          collect_apparatus_ledger_tables)
    report['apparatus_ledger_tables'] = collect_apparatus_ledger_tables(extracted)
    facts, binding_payload, report = apply_apparatus_ledger_equipment(
        extracted, facts, binding_payload, report, profile,
        apparatus=report['apparatus_ledger_tables'])
    report['rows'].extend(report['apparatus_ledger_rows'])
    extra_relations = ()
    if standard_applications:
        from .standard_applications import validate_standard_applications
        standard_review = validate_standard_applications(
            extracted, logical['rows'], row_entities, standard_applications, sheet=sheet)
        extra_relations = standard_review['relations']
        report['standard_applications'] = {
            'policy': standard_review['policy'],
            'relation_type': standard_review['relation_type'],
            'accepted': standard_review['accepted'],
            'rejected': standard_review['rejected'],
            'deduplicated': standard_review['deduplicated'],
            'applications': standard_review['applications'],
        }
    add_plan_materials(extracted, facts, binding_payload, report, profile, engineering['items'],
                       verified_records=verified_plan_bindings)
    add_text_table_materials(extracted, facts, binding_payload, report, profile,
                             extra_relations=extra_relations)
    require_valid('structured_facts', facts)
    # Keep the review readable when material/support rows are interleaved by
    # the registered template blocks; row 4 stays first for the project header.
    report['rows'] = sorted(report['rows'], key=lambda entry: entry['row'])
    return facts,binding_payload,report
