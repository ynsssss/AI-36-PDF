"""Post-mapper review: distinguish physical writes, execution and open decisions.

This layer reports evidence; it never grants write permissions or edits facts.
"""
from __future__ import annotations

import hashlib
import json


_DATE_QUESTION = ('Источник АИС КС уже утверждён. Подтвердить семантику буквального поля '
                  'oo.plan_comissioning_date, формат/null Excel и применение к новым объектам; '
                  'существующей опоре дату новой линии не присваивать.')


def finalize_review(facts, review, mapped):
    """Build current questions from target coverage, preserving the old list as history."""
    review.setdefault('question_history', list(review.get('questions', [])))
    items = []
    for coverage in review.get('cell_coverage', []):
        state = coverage['status']
        if (state != 'written' and 'заземляющего проводника' in coverage.get('header', '').casefold()
                and _chulpanovo_omission(facts)):
            coverage.update(status='allowed_omission', reason='chulpanovo.grounding-parent-review',
                            rule_ids=['chulpanovo.grounding-parent-review'])
            continue
        if state == 'not_applicable' or (state == 'written'
                and coverage.get('resolution_status', 'complete') == 'complete'):
            continue
        header = coverage.get('header', '').casefold()
        reason = coverage.get('reason') or 'Требуется проверка локального пути извлечения/привязки.'
        owner, kind = 'developer', 'technical_gap'
        if state == 'source_conflict':
            owner, kind = 'engineer', 'source_conflict'
        elif state == 'policy_unconfirmed':
            owner, kind = 'engineer', 'business_decision'
        elif state == 'source_missing':
            owner, kind = 'engineer', 'source_required'
        # A blank category is not itself an unresolved customer decision:
        # approved policy already directs unclassified bound items to «Прочее».
        if 'дата ввода' in header:
            reason = _DATE_QUESTION
        # A mapper failure is a developer task, not another request for a saved answer.
        if state == 'written':
            owner, kind = 'developer', 'technical_gap'
        target = {'sheet': review['sheet'], 'cell': coverage['cell']}
        fact_ids = sorted(set(coverage.get('candidate_fact_ids', []))
                          | ({coverage['fact_id']} if coverage.get('fact_id') else set()))
        evidence = [p for fact in facts['facts'] if fact['fact_id'] in fact_ids
                    for p in fact.get('provenance', [])]
        identity = f"{review['sheet']}:{coverage['cell']}:{state}"
        items.append({'question_id': hashlib.sha256(identity.encode()).hexdigest()[:16],
                      'status': 'open', 'type': kind, 'owner': owner, 'header': header,
                      'question': reason, 'reason_code': state,
                      'cells': coverage['cell'], 'targets': [target],
                      'entity_ids': [coverage['entity_id']] if coverage.get('entity_id') else [],
                      'fact_ids': fact_ids, 'rule_ids': [], 'evidence_refs': evidence,
                      'sources': sorted({p['page'] for p in evidence if p.get('page') is not None}),
                      'release_condition': ('Устранить технический пробел и повторить mapper.'
                                            if owner == 'developer' else
                                            'Предоставить адресное решение/источник для указанных целей.')})
    for candidate in review.get('unverified_plan_materials', []):
        label = candidate.get('mark_raw', 'материал')
        items.append({'question_id':hashlib.sha256(json.dumps(candidate, sort_keys=True).encode()).hexdigest()[:16],
            'status':'open', 'owner':'developer', 'type':'technical_gap', 'header':'saved_plan_association',
            'question':f'Для {label} нет сохранённой проверенной привязки к родителю; близость OCR-подписи не является доказательством.',
            'reason_code':'saved_verified_association_required', 'cells':'строка материала не подтверждена',
            'targets':[], 'entity_ids':[], 'fact_ids':[], 'rule_ids':[], 'sources':[candidate['page']],
            'evidence_refs':[candidate], 'release_condition':'Нужно сохранённое source-bound подтверждение связи; новое распознавание схем не входит в текущий scope.'})
    from .engineering_items import engineering_dispositions
    review['engineering_dispositions'] = engineering_dispositions(facts, review, mapped)
    for entry in review['engineering_dispositions']:
        if entry['terminal']:
            continue
        items.append({
            'question_id': entry['source_item_id'], 'source_item_id': entry['source_item_id'],
            'status': 'open', 'owner': entry['owner'],
            'type': 'source_conflict' if entry['disposition'] == 'quantity_conflict' else
                    'business_decision' if entry['owner'] == 'engineer' else 'technical_gap',
            'header': 'engineering_source', 'question': entry['next_action'],
            'reason_code': entry['disposition'], 'cells': 'строка материала не подтверждена',
            'targets': entry['physical_writes'], 'entity_ids': [entry['parent_entity_id']] if entry['parent_entity_id'] else [],
            'fact_ids': entry['fact_ids'], 'rule_ids': entry['rule_ids'],
            'sources': [entry['page']], 'evidence_refs': entry['evidence_refs'],
            'release_condition': entry['required_evidence']})
    grouped = {}
    for item in items:
        family = 'geometry' if 'координата' in item['header'] or 'корордината' in item['header'] else item['header']
        key = (item['owner'], item['type'], item['question'], family, item.get('source_item_id'))
        if key not in grouped:
            grouped[key] = item
            continue
        previous = grouped[key]
        for field in ('targets', 'entity_ids', 'fact_ids', 'rule_ids', 'evidence_refs', 'sources'):
            existing = {json.dumps(value, sort_keys=True, ensure_ascii=False) for value in previous[field]}
            previous[field].extend(value for value in item[field]
                                   if json.dumps(value, sort_keys=True, ensure_ascii=False) not in existing)
        if previous['targets']:
            previous['cells'] = ', '.join(target['cell'] for target in previous['targets'])
    items = list(grouped.values())
    # Explicit source-reviewed questions are not superseded just because a
    # provisional value is physically writable (e.g. its official name).
    for original in review.get('question_history', []):
        if (_chulpanovo_omission(facts) and original.get('field_keys')
                and all(field.startswith('grounding.') for field in original['field_keys'])):
            # Keep the source review in history, not as a request to undo an
            # already approved, project-specific omission.
            continue
        if not original.get('field_keys'):
            # No worksheet row means no cell-coverage record can resurrect this
            # issue. Keep it active for developer triage, not as a new customer ask.
            items.append({**original,
                'question_id':hashlib.sha256(json.dumps(original, sort_keys=True).encode()).hexdigest()[:16],
                'status':'open', 'owner':'developer', 'type':'technical_gap',
                'reason_code':'untriaged_discovery_question', 'targets':[],
                'entity_ids':[], 'fact_ids':[], 'rule_ids':[],
                'release_condition':'Проверить исходное свидетельство и идентичность; не создавать строку догадкой.'})
            continue
        items.append({**original, 'question_id': hashlib.sha256(json.dumps(original, sort_keys=True).encode()).hexdigest()[:16],
                      'status':'open', 'owner':'engineer', 'type':'business_decision',
                      'reason_code':'explicit_local_review', 'targets':[
                          {'sheet':review['sheet'], 'cell':cell.strip()}
                          for cell in original['cells'].split(';') if 'строка' not in cell],
                      'entity_ids':[], 'fact_ids':[], 'rule_ids':[],
                      'release_condition':'Адресно разрешить сохранённый вопрос локального review.'})
    review['review_items'] = items
    review['questions'] = [item for item in items if item['owner'] != 'developer']
    review['status'] = ('customer_review_required' if review['questions'] else
                        'technical_review_required' if items else 'complete')
    outcomes = []
    digest = facts.get('document', {}).get('sha256')
    decisions = list(facts.get('applied_customer_decisions', []))
    template_proof = review.get('template_verification', {})
    if template_proof.get('template_integrity') == 'passed':
        from .decision_rules import load_customer_decisions
        for decision in load_customer_decisions()['decisions']:
            scope = decision['scope']
            is_template = scope.get('kind')=='canonical_template' and scope.get('source_workbook_sha256')==template_proof.get('source_workbook_sha256')
            is_example = scope.get('kind')=='supplied_examples_only' and any(
                entry.get('sha256')==template_proof.get('source_workbook_sha256') for entry in scope.get('workbook_scopes', []))
            if (is_template or is_example) and not any(d['decision_id']==decision['decision_id'] for d in decisions):
                decisions.append(decision)
    for decision in decisions:
        scope = decision.get('scope', {})
        if scope.get('document_sha256') is not None and scope['document_sha256'] != digest:
            continue
        for rule in decision.get('rules', []):
            blocked = [issue for issue in mapped.get('review_issues', [])
                       if issue.get('decision_id') == decision['decision_id']
                       and issue.get('rule_id') == rule['rule_id']]
            executed = next((action for action in review.get('rule_actions', [])
                             if action.get('document_sha256') == digest
                             and action.get('decision_id') == decision['decision_id']
                             and action.get('rule_id') == rule['rule_id']), None)
            from .decision_rules import material_gate_release
            released = [write for write in mapped.get('writes', [])
                        if (fact := next((f for f in facts['facts'] if f['fact_id']==write['fact_id']), None))
                        and material_gate_release(digest, rule['rule_id'], fact, facts['facts'])]
            affected_ids = sorted({path[len('/facts/'):] for issue in blocked
                                   for path in issue.get('affected_paths', []) if path.startswith('/facts/')})
            outcome = {'decision_id': decision['decision_id'], 'rule_id': rule['rule_id'],
                       'document_sha256': digest, 'status': 'blocked',
                       'action': 'write_blocked' if blocked else 'not_evidenced',
                       'reason_code': 'policy_gate' if blocked else 'implementation_not_evidenced',
                       'fact_ids': affected_ids, 'entity_ids':[], 'targets':[],
                       'evidence_refs': blocked, 'written_targets': [],
                       'release_condition': rule.get('release_condition') or rule.get('statement')}
            if executed and not blocked:
                outcome.update(executed)
                outcome['written_targets'] = [{'sheet':w['sheet'], 'cell':w['cell']}
                    for w in mapped.get('writes', []) if w['fact_id'] in executed.get('fact_ids', [])]
            if released:
                outcome.update(status='partial' if blocked else 'applied',
                               action='release_verified_material_pair',
                               reason_code='scoped_release_with_remaining_blocks' if blocked else 'explicit_approval_and_source_binding',
                               release_condition=(rule.get('release_condition') or 'Для остальных позиций требуется доказанная связь изделия, родителя и количества.') if blocked else None,
                               fact_ids=sorted(set(affected_ids) | {write['fact_id'] for write in released}),
                               written_targets=[{'sheet':w['sheet'], 'cell':w['cell']} for w in released])
            if not executed and not released:
                known = _known_policy_result(rule['rule_id'], facts, review, mapped)
                if known is not None:
                    outcome.update(known)
            referenced = [f for f in facts['facts'] if f['fact_id'] in outcome['fact_ids']]
            outcome['entity_ids'] = sorted({f['entity_id'] for f in referenced if f.get('entity_id')})
            outcome['evidence_refs'].extend(p for f in referenced for p in f.get('provenance', []))
            outcomes.append(outcome)
    review['customer_decision_outcomes'] = outcomes


def _chulpanovo_omission(facts):
    digest = 'e61ade0bac2e494c2872dedc8159deb1f3e1c73ba0b7d0092965d9566a36442a'
    return facts.get('document', {}).get('sha256') == digest and any(
        d.get('scope', {}).get('document_sha256') == digest
        and 36 in d.get('scope', {}).get('pages', [])
        and any(r.get('rule_id') == 'chulpanovo.grounding-parent-review' for r in d.get('rules', []))
        for d in facts.get('applied_customer_decisions', []))


def _known_policy_result(rule_id, facts, review, mapped):
    """Report concrete built-in gates; never execute arbitrary saved statements."""
    writes = mapped.get('writes', [])
    metadata = facts.get('project_metadata', {})
    pdf_only = review.get('source_boundary', {}).get('mode') == 'pdf_only'
    blocked_reasons = {
        'commissioning-date.literal-field-pending-confirmation':'date_field_semantics_and_target_approval_required',
        'havan.page24-unbound-specification':'verified_product_description_and_item_parent_required_for_scoped_release',
        'havan.support-type-sv95':'support_family_selection_not_executed_for_this_path',
        'supports.havan-statuses':'new_operational_numbers_require_explicit_local_crosswalk',
        'havan.grounding-downlead-only':'downlead_section_unit_and_support_scope_unconfirmed',
        'havan.grounding-circle-area-open':'diameter_is_not_area_no_conversion_authorized',
        'havan.grounding-category-not-support-number':'support_category_is_not_individual_support_allocation',
        'havan.page27-support-allocation-open':'explicit_support_allocation_source_required',
        'chulpanovo.grounding-section-candidate':'project_candidate_is_not_support_bound',
        'chulpanovo.grounding-parent-review':'customer_allows_omission_no_support_matrix',
    }
    if rule_id == 'chulpanovo.grounding-parent-review' and _chulpanovo_omission(facts):
        return {'status': 'allowed_omission', 'action': 'retain_project_candidate_without_support_write',
                'reason_code': 'customer_allows_omission_no_support_matrix'}
    if rule_id in blocked_reasons:
        status = 'not_applicable' if pdf_only and rule_id.startswith('commissioning-date.') else 'blocked'
        return {'status':status, 'action':'retain_scoped_block', 'reason_code':blocked_reasons[rule_id]}
    if rule_id in {'coordinates.allowed-crs', 'coordinates.require-explicit-axis-order'}:
        geometry = [w for w in writes if w['field_key'].startswith('geometry.')]
        return {'status':'applied' if geometry else 'blocked',
                'action':'validated_explicit_coordinate_metadata' if geometry else 'keep_geometry_blocked',
                'reason_code':'source_bound_xy_written' if geometry else 'explicit_crs_zone_axes_and_parent_required',
                'fact_ids':sorted({w['fact_id'] for w in geometry}),
                'written_targets':[{'sheet':w['sheet'],'cell':w['cell']} for w in geometry]}
    if rule_id == 'commissioning-date.ais-only':
        valid = metadata.get('source_system') == 'AIS_KS' and metadata.get('source_document_sha256') == facts.get('document', {}).get('sha256')
        return {'status':'applied' if valid or pdf_only else 'blocked',
                'action':'exclude_ais_values_from_pdf_only' if pdf_only else 'validate_ais_metadata_source',
                'reason_code':'explicit_pdf_only_boundary' if pdf_only else 'same_document_ais_source' if valid else 'scoped_metadata_required'}
    if rule_id == 'supports.poster-list-mismatch':
        return {'status':'not_applicable','action':'retain_context_without_poster_export',
                'reason_code':'no_poster_target_in_selected_template_path'}
    if rule_id == 'supports.local-operational-id-separation':
        local = [f for f in facts['facts'] if str(f.get('entity_id') or '').startswith('support:plan:')
                 and f['field_key']=='support.plan_mark']
        operational = [w for w in writes if w['field_key']=='support.operational_id']
        return {'status':'applied' if local and not operational else 'blocked',
                'action':'retain_local_entities_without_operational_crosswalk',
                'reason_code':'local_identifiers_kept_separate' if local and not operational else 'identity_separation_requires_review',
                'fact_ids':[f['fact_id'] for f in local]}
    if rule_id == 'havan.page27-aggregate-total':
        unbound = [c for c in facts.get('unbound_components', []) if c.get('source_page')==27]
        copied = [w for w in writes if any(w['entity_id']==c['entity_id'] for c in unbound)]
        return {'status':'applied' if unbound and not copied else 'not_applicable' if not unbound else 'blocked',
                'action':'retain_unallocated_aggregate_without_multiplication',
                'reason_code':'aggregate_retained_unallocated' if unbound and not copied else 'aggregate_not_present' if not unbound else 'aggregate_copy_requires_review',
                'evidence_refs':[e for c in unbound for e in c.get('evidence', [])]}
    template_proof = review.get('template_verification', {})
    if rule_id in {'template.canonical-workbook', 'template.per-sheet-structure'}:
        valid = template_proof.get('template_integrity')=='passed'
        return {'status':'applied' if valid else 'blocked', 'action':'validate_registered_template',
                'reason_code':'registered_blank_and_sheet_structure_verified' if valid else 'export_integrity_verification_required',
                'evidence_refs':[template_proof] if valid else []}
    if rule_id in {'materials.exact-example-mappings', 'materials.repeat-category-slots', 'materials.other-only-after-parent'}:
        material = [w for w in writes if w['field_key'].startswith('material.')]
        if rule_id=='materials.exact-example-mappings':
            selected_ids = {f['fact_id'] for f in facts['facts'] if any(
                p.get('config', {}).get('rule_id')=='materials.exact-example-mappings' for p in f.get('provenance', []))}
            selected = [w for w in material if w['fact_id'] in selected_ids]
            action, reason = 'use_unique_example_classification', 'exact_example_correspondence_written'
        elif rule_id=='materials.repeat-category-slots':
            selected = material
            action, reason = 'use_existing_atomic_category_slots', 'distinct_slots_without_new_support_rows'
        else:
            selected = [w for w in writes if w['field_key']=='support.other_materials']
            action, reason = 'retain_parent_scoped_unclassified_items', 'unclassified_items_retained_under_proven_parent'
        return {'status':'applied' if selected else 'not_applicable', 'action':action,
                'reason_code':reason if selected else 'no_matching_material_operation_in_this_run',
                'fact_ids':sorted({w['fact_id'] for w in selected}),
                'written_targets':[{'sheet':w['sheet'],'cell':w['cell']} for w in selected]}
    return None


