"""Bridge existing plan-callout evidence to already confirmed discovery rows."""
from collections import defaultdict
import json
import re
import hashlib
from pathlib import Path

from .decision_rules import load_supplemental_policy
from .candidates import _page_spans, _provenance
from .contracts import Candidate
from .rules import resolve_fact_group
from .structured_facts import _fact_from_group


def _report_quantity_conflict(review, entity, mark, alternatives, parents):
    """Retain both readings and mark the affected source items, not unrelated siblings."""
    from copy import deepcopy
    alternatives = deepcopy(alternatives)
    evidence = [e for alternative in alternatives for e in alternative.get('evidence', [])]
    record = {'entity_id':entity, 'mark':mark, 'status':'quantity_conflict',
              'alternatives':alternatives, 'evidence':evidence}
    review.setdefault('material_quantity_conflicts', []).append(record)
    for relation in review.get('material_relations', []):
        if relation['entity_id'] == entity and relation['mark'] == mark:
            relation['status'] = 'quantity_conflict'
    for source in review.get('engineering_items', []):
        if source.get('mark_raw') != mark:
            continue
        parent = source.get('parent_reference')
        local = re.fullmatch(r'support:plan:(\d+)', parent or '')
        bound_parent = parents.get(local[1]) if local else parent
        same_row = any(e.get('page') == source.get('page')
                       and e.get('block_indices') == source.get('block_indices') for e in evidence)
        if bound_parent == entity or same_row:
            source.setdefault('source_reading_status', source.get('status'))
            source['status'] = 'conflicting_evidence'
            source['quantity_conflict'] = record
    review['plan_bound_materials'][:] = [bound for bound in review.get('plan_bound_materials', [])
        if not (bound['entity_id'] == entity and bound['mark'] == mark)]
    return record


def add_text_table_materials(extracted, facts, bindings, review, profile, *, extra_relations=()):
    """Accept explicit text/row relations, never diagram proximity or totals."""
    from .material_source_view import material_source_spans
    from decimal import Decimal
    from .narrative_equipment import extract_narrative_equipment, resolved_equipment_quantities, _cabinet_identity, single_support_label
    from .material_bindings import canonical_material_unit, positive_piece_count
    from .support_identity import agrees_with_circuit, circuit_marks, support_circuit_marks
    sheet = review['sheet']
    parents = {entity.rsplit(':', 1)[1]: entity
               for entity in bindings['row_entities'].get(sheet, {}).values()
               if re.fullmatch(r'support:' + extracted['document']['sha256'][:12] + r':local:\d+', entity)}
    pages = {p['page']: p for p in extracted['pages']}

    def parent_accepts(label, text):
        marks = circuit_marks(text) | support_circuit_marks(text, label)
        if not marks:
            return True  # The existing literal individual-parent rule still applies.
        proof = review.get('support_parent_proofs', {}).get(parents[label])
        return proof is not None and all(agrees_with_circuit(mark, proof['circuit']) for mark in marks)

    rows = review.get('logical_engineering_rows', [])
    # Reconstruct from source, not from caller-supplied offsets. Composite
    # blocks legitimately contain several roles in one original text block.
    from .logical_engineering_rows import reconstruct_engineering_rows
    verified_composite_rows = reconstruct_engineering_rows(extracted)['rows'] if any(
        row.get('composite_proof') for row in rows) else []
    relations = [dict(relation) for relation in extra_relations]
    for row in rows:
        if (row.get('status') not in {'readable', 'numeric_consensus_verified'}
                or row.get('evidence_source', 'ocr') not in {'ocr', 'native_text'} or not row.get('mark_raw')
                or not re.fullmatch(r'\d+(?:[.,]\d+)?', row.get('quantity_raw') or '')
                or not row.get('unit_raw')):
            continue
        quantity = Decimal(row['quantity_raw'].replace(',', '.'))
        if quantity <= 0:
            continue
        indices = row.get('native_block_indices' if row.get('evidence_source') == 'native_text' else 'block_indices', [])
        blocks = material_source_spans(pages[row['page']], row.get('evidence_source', 'ocr'))
        if not indices or any(type(i) is not int or i not in blocks for i in indices):
            continue
        # The parent phrase must be in this reconstructed row, not a nearby block.
        description = row.get('description_raw') or ''
        label = single_support_label(description)
        if label not in parents:
            continue
        source_text = ' '.join(blocks[i]['text'] for i in indices)
        if not parent_accepts(label, source_text):
            continue
        if row.get('scope') in {'support_type', 'support_category', 'type_reference', 'aggregate'}:
            continue
        if row.get('composite_proof'):
            if not any(row == candidate for candidate in verified_composite_rows):
                continue
        else:
            if description not in source_text or row['mark_raw'] not in source_text:
                continue
            roles = [[blocks[i] for i in indices if blocks[i]['text'].strip() == value.strip()]
                     for value in (description, row['mark_raw'], row['unit_raw'], row['quantity_raw'])]
            if any(len(matches) != 1 for matches in roles):
                continue
            boxes = [matches[0]['bbox_px'] for matches in roles]
            if min(b[3] for b in boxes) <= max(b[1] for b in boxes):
                continue
        relations.append({'entity_id':parents[label], 'mark':row['mark_raw'],
            'quantity':float(quantity), 'unit':row['unit_raw'],
            'relation_type':'explicit_table_parent', 'evidence':[row]})
    narrative = extract_narrative_equipment(extracted)['items']
    quantities = resolved_equipment_quantities(extracted, narrative, rows)
    for item in narrative:
        parent = re.fullmatch(r'support:plan:(\d+)', item.get('parent_reference') or '')
        if not parent or parent[1] not in parents:
            continue
        matches = [r for r in quantities.get(item['parent_reference'], [])
                   if r['identity'] == _cabinet_identity(item['mark_raw'])]
        if len(matches) != 1:
            continue
        resolved = matches[0]
        relations.append({'entity_id':parents[parent[1]], 'mark':item['mark_raw'],
            'quantity':resolved['quantity'], 'unit':resolved['unit'],
            'relation_type':'narrative_installation_join',
            'evidence':[item, *resolved['quantity_rows']]})
    review['material_relations'] = relations
    grouped = defaultdict(list)
    for relation in relations:
        if canonical_material_unit(relation['unit']) == 'шт' and not positive_piece_count(relation['quantity']):
            relation['status'] = 'invalid_piece_count'
            continue
        grouped[relation['entity_id'], relation['mark']].append(relation)
    by_parent = defaultdict(list)
    for (entity, mark), group in grouped.items():
        # Corroborate each item before merging with an already confirmed AV fact;
        # the old item's independent pages cannot validate a new OCR reading.
        evidence_pages = {e['page'] for relation in group for e in relation['evidence']}
        if len(evidence_pages) < 2:
            for relation in group:
                relation['status'] = 'independent_reading_required'
            continue
        if len({(r['quantity'], canonical_material_unit(r['unit'])) for r in group}) == 1:
            by_parent[entity].append({**group[0], 'evidence':[
                evidence for relation in group for evidence in relation['evidence']]})
        else:
            by_parent[entity].append({**group[0], 'conflicting_alternatives':group,
                'evidence':[e for relation in group for e in relation['evidence']]})
    for entity, entries in by_parent.items():
        prior = next((f for f in facts['facts'] if f['entity_id'] == entity
                      and f['field_key'] == 'support.other_materials'), None)
        if prior and prior['status'] != 'present':
            continue
        payload = json.loads(prior['normalized_value']) if prior else {
            'schema_version':'1.0.0', 'parent_entity_id':entity, 'items':[]}
        proof = list(prior['provenance']) if prior else []
        accepted = []
        for entry in entries:
            existing = [i for i in payload['items'] if i.get('mark_raw') == entry['mark']]
            if existing:
                if (not entry.get('conflicting_alternatives') and len(existing) == 1
                        and existing[0].get('quantity') == entry['quantity']
                        and canonical_material_unit(existing[0].get('unit')) == canonical_material_unit(entry['unit'])
                        and existing[0].get('status') in {None, 'resolved', 'confirmed'}):
                    continue
                alternatives = [{'quantity':item.get('quantity'), 'unit':item.get('unit'),
                    'source_pages':item.get('source_pages', []), 'provenance':list(proof),
                    'raw_labels':item.get('raw_labels', [])} for item in existing]
                alternatives.extend(entry.get('conflicting_alternatives') or [entry])
                conflict = _report_quantity_conflict(review, entity, entry['mark'], alternatives, parents)
                for item in existing:
                    item.update(quantity=None, unit=None, status='quantity_conflict',
                        quantity_alternatives=[{'quantity':a.get('quantity'), 'unit':a.get('unit'),
                            'source_pages':a.get('source_pages') or sorted({e['page'] for e in a.get('evidence', [])})}
                            for a in conflict['alternatives']])
                entry['status'] = 'quantity_conflict'
            elif entry.get('conflicting_alternatives'):
                _report_quantity_conflict(review, entity, entry['mark'], entry['conflicting_alternatives'], parents)
                continue
            else:
                # The item label is its own source row. The application chain
                # remains complete in provenance, not repeated inside each AV item.
                label_evidence = (entry['evidence'][:1]
                                  if entry['relation_type'] == 'verified_standard_application_join'
                                  else entry['evidence'])
                payload['items'].append({'mark_raw':entry['mark'], 'quantity':entry['quantity'],
                    'unit':entry['unit'], 'category':None, 'status':'resolved',
                    **({'quantity_basis': 'По типовой спецификации для установки; не индивидуальная поопорная ведомость'}
                       if entry['relation_type'] == 'verified_standard_application_join' else {}),
                    'raw_labels':[e.get('raw_text', entry['mark']) for e in label_evidence],
                    'source_pages':sorted({e['page'] for e in entry['evidence']})})
            for evidence in entry['evidence']:
                page = pages[evidence['page']]
                spans = material_source_spans(page, evidence.get('evidence_source', 'ocr'))
                proof.extend(_provenance(extracted['document']['sha256'], page['page'], page,
                    {**spans[i], 'config':{**spans[i].get('config', {}),
                     'relation_type':entry['relation_type'], 'relation_evidence':entry['evidence']}}).__dict__
                    for i in evidence.get('native_block_indices' if evidence.get('evidence_source') == 'native_text' else 'block_indices', []))
            accepted.append(entry)
        if not accepted:
            continue
        from .contracts import Provenance
        value = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        candidate = Candidate(value, value, None, 'materials', 'document_text',
                              tuple(Provenance(**p) for p in proof), None, None)
        fact = _fact_from_group(resolve_fact_group(field_key='support.other_materials', entity_hint=entity,
            candidates=[candidate], rule_id='completion.explicit_text_table_relation.v1'))
        if prior:
            facts['facts'].remove(prior)
        facts['facts'].append(fact)
        # A positively resolved material relationship is not an unresolved user
        # warning. Mapping failures remain independently visible to the mapper.
        for relation in relations:
            if relation.get('status') not in {None, 'resolved'}:
                continue
            if relation['entity_id'] == entity and any(
                    item.get('status') == 'resolved' and item['mark_raw'] == relation['mark']
                    and item['quantity'] == relation['quantity']
                    and canonical_material_unit(item['unit']) == canonical_material_unit(relation['unit'])
                    for item in payload['items']):
                relation['status'] = 'resolved'
        for entry in accepted:
            if entry.get('status') != 'quantity_conflict':
                review['plan_bound_materials'].append({**entry, 'status':'category_review_required'})
        if not prior:
            sp = profile['sheets'][sheet]
            columns = [c for c, h in sp['header_paths'].items() if h.strip().casefold() == 'прочее']
            row = next(r for r, e in bindings['row_entities'][sheet].items() if e == entity)
            if len(columns) == 1 and f'{columns[0]}{row}' in sp['allowed_write_cells']:
                bindings['bindings'].append({'fact_id':fact['fact_id'], 'entity_id':entity,
                    'sheet':sheet, 'cell':f'{columns[0]}{row}', 'row_role':'support',
                    'semantic_header_path':sp['header_paths'][columns[0]]})


def add_plan_materials(extracted, facts, bindings, review, profile, engineering_items, *, verified_records=None):
    """Do not create parents, infer operational IDs, or allocate aggregate quantities."""
    sheet = review['sheet']
    row_entities = bindings['row_entities'].get(sheet, {})
    by_local = {entity.rsplit(':', 1)[1]: (entity, int(row))
                for row, entity in row_entities.items()
                if re.fullmatch(r'support:'+extracted['document']['sha256'][:12]+r':local:\d+', entity)}
    pages = {p['page']: p for p in extracted['pages']}
    grouped = defaultdict(list)
    from .plan_verification import verify_plan_crop
    verified = (load_supplemental_policy('execution_approvals.v1.json').get('verified_plan_bindings', [])
                if verified_records is None else verified_records)
    review['unverified_plan_materials'] = []
    for item in engineering_items:
        parent = re.fullmatch(r'support:plan:(\d+)', item.get('parent_reference') or '')
        if (item.get('item_kind') != 'plan_callout' or item.get('status') != 'readable'
                or not parent or parent[1] not in by_local
                or not item.get('mark_raw') or not re.fullmatch(r'[1-9]\d*', item.get('quantity_raw') or '')):
            continue
        page = pages[item['page']]
        render = Path(page.get('render', {}).get('path', ''))
        spans = _page_spans(page)
        source = [{'text':spans[index]['text'], 'bbox_px':list(spans[index].get('bbox_px') or ())}
                  for index in item['block_indices']]
        verified_record = next((record for record in verified
            if record.get('document_sha256') == extracted['document']['sha256']
            and record.get('page') == item['page'] and record.get('parent_reference') == item['parent_reference']
            and record.get('mark_raw') == item['mark_raw'] and record.get('quantity_raw') == item['quantity_raw']
            and record.get('unit') == 'шт' and record.get('evidence') == source
            and record.get('verification') == 'visual_review' and record.get('reviewer')
            and record.get('dpi') == page.get('render', {}).get('dpi')
            and render.is_file() and record.get('render_sha256') == hashlib.sha256(render.read_bytes()).hexdigest()
            and verify_plan_crop(extracted, page, record)), None)
        if verified_record is None:
            review['unverified_plan_materials'].append({**item, 'reason_code':'saved_verified_association_required'})
            continue
        grouped[by_local[parent[1]][0], item['mark_raw']].append({**item, 'verified_association':verified_record})
    per_parent = defaultdict(list)
    for (entity, mark), items in grouped.items():
        if len({i['quantity_raw'] for i in items}) != 1:
            continue
        proof = []
        for item in items:
            page = pages[item['page']]
            spans = _page_spans(page)
            proof.extend(_provenance(extracted['document']['sha256'], page['page'], page,
                         {**spans[i], 'config':{**spans[i].get('config', {}),
                          'saved_verified_association':item['verified_association']}})
                         for i in item['block_indices'])
        per_parent[entity].append((mark, int(items[0]['quantity_raw']), items, proof))
    sheet_profile = profile['sheets'][sheet]
    other_columns = [col for col, header in sheet_profile['header_paths'].items()
                     if header.strip().casefold() == 'прочее']
    for entity, entries in per_parent.items():
        payload = {'schema_version':'1.0.0', 'parent_entity_id':entity, 'items':[
            {'mark_raw': mark, 'quantity': qty, 'unit':'шт', 'category':None,
             'raw_labels':[item.get('raw_text', item['mark_raw']) for item in items],
             'source_pages':sorted({item['page'] for item in items})}
            for mark, qty, items, _ in entries]}
        value = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        proof = tuple(p for _, _, _, proofs in entries for p in proofs)
        candidate = Candidate(value, value, None, 'materials', 'plan_callout', proof, None, None)
        fact = _fact_from_group(resolve_fact_group(field_key='support.other_materials', entity_hint=entity,
            candidates=[candidate], rule_id='completion.confirmed_discovery_plan_materials.v1'))
        facts['facts'].append(fact)
        for mark, qty, items, _ in entries:
            review['plan_bound_materials'].append({'entity_id':entity, 'mark':mark, 'quantity':qty,
                'unit':'шт', 'status':'category_review_required', 'evidence':items})
        row = next(int(r) for r, e in row_entities.items() if e == entity)
        if len(other_columns) == 1 and f'{other_columns[0]}{row}' in sheet_profile['allowed_write_cells']:
            bindings['bindings'].append({'fact_id':fact['fact_id'], 'entity_id':entity,
                'sheet':sheet, 'cell':f'{other_columns[0]}{row}', 'row':row, 'row_role':'support',
                'semantic_header_path':sheet_profile['header_paths'][other_columns[0]]})
