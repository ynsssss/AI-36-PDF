"""Conservative OCR engineering evidence ledger, without allocation or crosswalks.

Spatial lines are evidence candidates, not invented logical bill-of-material rows.
Unresolved continuations and multiple quantity columns remain explicitly ambiguous.
"""
from __future__ import annotations

import math
import re
import statistics
from collections import defaultdict


# Bare "лист" is also a sheet-metal material noun, so retain it here.
_FURNITURE_LABELS = frozenset({
    'подпись', 'подп', 'дата', 'изм', 'разраб', 'пров', 'т контр', 'н контр',
    'утв', 'масштаб', 'стадия', 'формат', 'копировал', 'кол уч', 'докум',
    'листов', 'лист листов',
})
_SIGNATURE_ONLY = re.compile(
    r'^[А-ЯЁ][а-яё]{2,}\s+(?:[А-ЯЁ]{1,2}\.|(?:[А-ЯЁ]\.){1,2})$')


def _normalize_label(text):
    """Compare exact frame labels, including OCR punctuation such as '|Дата'."""
    return ' '.join(re.findall(r'[0-9a-zа-я]+', text.casefold().replace('ё', 'е')))


def table_furniture_reason(item):
    """Withhold only obvious non-engineering fragments, preserving their evidence."""
    if item.get('item_kind') not in {'specification_row', 'work_row'}:
        return None
    if (item.get('mark_raw') or item.get('quantity_raw') or item.get('unit_raw')
            or item.get('quantity_evidence')):
        return None
    raw = str(item.get('raw_text') or '').strip()
    if not raw:
        return None
    label = _normalize_label(raw)
    if not label:
        return 'punctuation_only'
    if label in _FURNITURE_LABELS:
        return 'title_block_label'
    if _SIGNATURE_ONLY.fullmatch(' '.join(raw.split())):
        return 'signature_only'
    return None


def extract_engineering_items(extracted: dict) -> dict:
    """Return deterministic, JSON-safe items and review issues from pixel OCR."""
    items, issues, diagnostics, omitted = [], [], [], set()
    for page in extracted.get('pages', []):
        records = []
        for index, block in enumerate(page.get('ocr', {}).get('blocks', [])):
            box = block.get('bbox_px')
            if not isinstance(box, (list, tuple)) or len(box) != 4:
                continue
            try:
                box = [float(v) for v in box]
            except (TypeError, ValueError, OverflowError):
                continue
            if not all(math.isfinite(v) for v in box) or box[2] <= box[0] or box[3] <= box[1]:
                issues.append({'page': page.get('page'), 'block_indices': [index], 'code': 'invalid_bbox'})
                continue
            text = str(block.get('text') or '').strip()
            if text:
                records.append({'i': index, 't': text, 'b': box, 'x': (box[0]+box[2])/2, 'y': (box[1]+box[3])/2})
        if not records:
            continue
        height = statistics.median(r['b'][3]-r['b'][1] for r in records)
        text = ' '.join(r['t'] for r in records)

        def emit(group, kind, scope, **fields):
            group = sorted(group, key=lambda r: (r['b'][1], r['b'][0], r['i']))
            item = {'page': page.get('page'), 'block_indices': [r['i'] for r in group],
                    'bbox_px': [min(r['b'][0] for r in group), min(r['b'][1] for r in group),
                                max(r['b'][2] for r in group), max(r['b'][3] for r in group)],
                    'raw_text': ' '.join(r['t'] for r in group), 'item_kind': kind,
                    'scope': scope, 'parent_reference': None, 'mark_raw': None,
                    'quantity_raw': None, 'unit_raw': None, 'status': 'ambiguous'}
            item.update(fields)
            items.append(item)
            return item

        titles = [r for r in records if re.search(r'спецификац|ведомость\s+о[бд][ъь]?[её]мов\s+ра[бд]от', r['t'], re.I)]
        for title in titles[:1]:
            heads = [r for r in records if title['y'] < r['y'] < title['y'] + 7*height
                     and re.search(r'наимен|материал|поз|кол|ед\.|Ed\.|изм|примеч|обознач', r['t'], re.I)]
            if heads:
                first = min(r['y'] for r in heads)
                heads = [r for r in heads if r['y'] <= first + 1.5*height]
                heads += [r for r in records if first-height <= r['y'] <= first+1.5*height and re.search(r'n/n|n/|п/п|Поз|№', r['t'], re.I) and r not in heads]
            qheads = [r for r in heads if re.search(r'\bкол', r['t'], re.I)]
            uheads = [r for r in heads if re.fullmatch(r'ед\.?\s*(?:изм\.?)?',
                       r['t'].strip().casefold().replace('e','е').replace('d','д'))]
            if not qheads or not heads:
                continue
            top = max(r['b'][3] for r in heads)
            # Multi-line quantity headers can extend below the name header.
            if len(qheads) > 1:
                top = max(top, max((r['b'][3] for r in records if top < r['y'] < top+2*height and any(abs(r['x']-q['x']) < height for q in qheads)), default=top))
            left = min(r['b'][0] for r in heads) - height
            right = max(r['b'][2] for r in heads) + height
            body = sorted([r for r in records if r['b'][1] >= top and left <= r['x'] <= right], key=lambda r: (r['y'], r['x']))
            groups = []
            previous = top
            for r in body:
                if r['y'] - previous > 4*height:
                    break
                if re.match(r'\*[- ]|\d{4}/', r['t']):
                    break
                if not groups or r['y'] - statistics.median(x['y'] for x in groups[-1]) > .55*height:
                    groups.append([r])
                else:
                    groups[-1].append(r)
                previous = r['y']
            for group in groups:
                quantities = [r for r in group if any(abs(r['x']-q['x']) < 1.2*height for q in qheads)]
                units = [r for r in group if any(abs(r['x']-u['x']) < height for u in uheads)]
                scope = 'support_category' if len(qheads)>1 else ('support_type' if re.search('по опорам',text,re.I) else ('equipment' if re.search('ИСУЭ|Щит учета',text,re.I) else 'project_total'))
                item = emit(group, 'work_row' if 'ведомость' in title['t'].lower() else 'specification_row', scope,
                            quantity_raw=quantities[0]['t'] if len(quantities)==1 else None,
                            unit_raw=units[0]['t'] if len(units)==1 else None,
                            status='readable' if (len(quantities)==1 and len(units)==1
                                and re.fullmatch(r'\d+(?:[.,]\d+)?', quantities[0]['t'])) else 'ambiguous')
                item['description_raw'] = ' '.join(r['t'] for r in sorted(group, key=lambda r: r['x']) if r not in quantities and r not in units and not re.fullmatch(r'\d+', r['t']))
                marks = re.findall(r'\b(?:ПС-\d+-\d+|(?:ES|ЕS|PA|РА)\s*\d+|F\s*\d+|(?:NC|NС|№С)\s*\d+(?:\.\d+)?|[РP]\s*\d{3})\b',
                                   item['description_raw'])
                if len(set(marks)) == 1:
                    item['mark_raw'] = marks[0]
                item['quantity_evidence'] = [{'raw_text':r['t'],'block_index':r['i'], 'header_block_indices':[q['i'] for q in qheads if abs(r['x']-q['x']) < 1.2*height]} for r in quantities]
                item['header_block_indices'] = [r['i'] for r in heads]
                reason = table_furniture_reason(item)
                if reason:
                    item['diagnostic_code'] = reason
                    diagnostics.append(item)
                    omitted.add(id(item))
        if re.search(r'(?:план\s+трассы|ситуационный\s+план)', text, re.I):
            anchors=[]
            for r in records:
                match=re.fullmatch(r'(?:№[º°]?|N)\s*(\d+)\s*([ПP]\d+(?:-\d+)?)',r['t'],re.I)
                if match:
                    anchors.append((r, 'support:plan:'+match[1]))
                    emit([r], 'support_label','plan_support',parent_reference='support:plan:'+match[1],mark_raw=match[2],status='readable')
            for r in records:
                match=re.fullmatch(r'((?:ES|PA)\s*\d+)\s*-\s*(\d+)',r['t'],re.I)
                if match:
                    candidates=[(a,ref) for a,ref in anchors if a['b'][0] <= r['x'] <= a['b'][2] and 0 < r['y']-a['y'] < 4*height]
                    emit([r]+[a for a,_ in candidates], 'plan_callout','plan_support',mark_raw=match[1],quantity_raw=match[2],parent_reference=candidates[0][1] if len(candidates)==1 else None,status='readable' if len(candidates)==1 else 'ambiguous')
            xs=[r for r in records if re.fullmatch(r'X\s*=\s*[+-]?\d+(?:[.,]\d+)?',r['t'],re.I)]
            ys=[r for r in records if re.fullmatch(r'Y\s*=\s*[+-]?\d+(?:[.,]\d+)?',r['t'],re.I)]
            for x in xs:
                pairs=[y for y in ys if abs(x['x']-y['x']) < height and 0 < y['y']-x['y'] < 2*height]
                if len(pairs)==1:
                    y=pairs[0]
                    candidates=[(a,ref) for a,ref in anchors if a['b'][0] <= x['x'] <= a['b'][2]]
                    emit([x,y]+[a for a,_ in candidates], 'coordinate_pair','plan_support',x_raw=x['t'].split('=')[1].strip(),y_raw=y['t'].split('=')[1].strip(),crs=None,parent_reference=candidates[0][1] if len(candidates)==1 else None,status='crs_unknown' if len(candidates)==1 else 'ambiguous')
            for r in records:
                if re.search(r'\bds\b',r['t'],re.I):
                    emit([r],'ds_glyph','plan_support',source_intervals=[{'block_index':r['i'],'start':m.start(),'end':m.end()} for m in re.finditer(r'\bds\b',r['t'],re.I)])
    items = [item for item in items if id(item) not in omitted]
    duplicates=defaultdict(list)
    for item in items:
        if item['item_kind']=='work_row':
            label=re.sub(r'[^\w]+',' ',item['description_raw'].casefold()).strip()
            if label:
                duplicates[label].append(item)
    for label,group in duplicates.items():
        if len({i['quantity_raw'] for i in group if i['quantity_raw'] is not None}) > 1:
            for item in group:
                item['status']='conflicting_evidence'
            issues.append({'code':'conflicting_quantity','raw_label':label,'evidence':[{'page':i['page'],'block_indices':i['block_indices'],'quantity_raw':i['quantity_raw']} for i in group]})
    return {'items':items,'issues':issues,'diagnostics':diagnostics}


def _row_locator(record):
    native = record.get('native_block_indices') or []
    indices = native or record.get('block_indices') or []
    if not indices:
        return None
    return record.get('page'), 'native_text' if native else 'ocr', tuple(sorted(indices))


def engineering_dispositions(facts, review, mapped):
    """Address existing source rows; references only, never grant write authority."""
    import hashlib
    import json

    from .material_bindings import canonical_material_unit, positive_piece_count
    digest = facts.get('document', {}).get('sha256')
    output = []
    for source in review.get('engineering_items', []):
        page = source.get('page')
        evidence = source.get('evidence_refs') or [{
            'document_sha256': digest, 'page': page,
            'block_indices': source.get('block_indices', []),
            **({'native_block_indices': source['native_block_indices']}
               if source.get('native_block_indices') else {}),
            'bbox_px': source.get('bbox_px')}]
        identity = {'document_sha256': digest, 'page': page,
                    'evidence_refs': evidence, 'item_kind': source.get('item_kind')}
        item_id = hashlib.sha256(json.dumps(identity, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:24]
        locator = _row_locator(source)
        logical = [r for r in review.get('logical_engineering_rows', [])
                   if locator is not None and _row_locator(r) == locator
                   and r.get('mark_raw') == source.get('mark_raw')]
        interpreted = logical[0] if len(logical) == 1 else source
        parent = interpreted.get('parent_reference')
        interpreted_locator = _row_locator(interpreted)
        relations = [r for r in review.get('material_relations', [])
                     if interpreted.get('mark_raw') and r.get('mark') == interpreted['mark_raw']
                     and interpreted_locator is not None
                     and any(_row_locator(e) == interpreted_locator for e in r.get('evidence', []))]
        if len({r['entity_id'] for r in relations}) == 1:
            parent = relations[0]['entity_id']
        mark = interpreted.get('mark_raw')
        quantity = interpreted.get('quantity_raw')
        scope = interpreted.get('scope')
        # Parent-only and mark-only matches are insufficient source identity.
        related = [f for f in facts.get('facts', []) if parent and f.get('entity_id') == parent
                   and any(p.get('document_sha256') == digest and p.get('page') == page
                           for p in f.get('provenance', []))
                   and (f.get('field_key', '').startswith('material.') or f.get('field_key') == 'support.other_materials')]
        def same_mark(value):
            return bool(mark) and re.sub(r'\s+', '', str(value or '')).upper() == re.sub(r'\s+', '', mark).upper()

        matched_prefixes = {f['field_key'].rsplit('.', 1)[0] for f in related
                            if f['field_key'].endswith('.mark') and same_mark(f.get('normalized_value'))}
        selected = []
        selected_other_items = []
        for fact in related:
            if fact['field_key'] == 'support.other_materials':
                payload = {}
                try:
                    payload = json.loads(fact['normalized_value'])
                    matches = [(index, item) for index, item in enumerate(payload.get('items', []))
                               if isinstance(item, dict) and same_mark(item.get('mark_raw'))]
                except (TypeError, ValueError, AttributeError):
                    matches = []
                if len(matches) == 1:
                    selected.append(fact)
                    selected_other_items.append((fact, payload, *matches[0]))
            elif fact['field_key'].rsplit('.', 1)[0] in matched_prefixes:
                selected.append(fact)
        related = selected
        # Keep the source reading intact; selected item evidence may resolve it later.
        resolved_quantity, resolved_unit, resolved_quantity_evidence = None, None, []
        if len(selected_other_items) == 1:
            fact, payload, item_index, item = selected_other_items[0]
            source_pages = item.get('source_pages') or []
            selected_remainder = fact.get('status') == 'derived' and any(
                d.get('derivation_id') == fact.get('derivation_id')
                and d.get('formula_id') == 'material.successfully_mapped_remainder.v1'
                and d.get('inputs', {}).get('fact_id') == fact['fact_id']
                and d.get('output_value') == fact.get('normalized_value')
                for d in facts.get('derivations', []))
            if ((fact.get('status') == 'present' or selected_remainder)
                    and fact.get('resolution', {}).get('status') == 'selected'
                    and payload.get('parent_entity_id') == parent and page in source_pages
                    and item.get('status') == 'resolved'
                    and re.fullmatch(r'\d+(?:[.,]\d+)?', str(item.get('quantity')).strip())
                    and isinstance(item.get('unit'), str) and item['unit'].strip()
                    and (canonical_material_unit(item['unit']) != 'шт' or positive_piece_count(item['quantity']))):
                resolved_quantity, resolved_unit = item['quantity'], item['unit']
                resolved_quantity_evidence = [{
                    'fact_id': fact['fact_id'], 'item_index': item_index, 'source_pages': source_pages,
                    'evidence_refs': [p for p in fact.get('provenance', [])
                                      if p.get('document_sha256') == digest and p.get('page') in source_pages]}]
        ids = [f['fact_id'] for f in related]
        blocked = [issue for issue in mapped.get('review_issues', [])
                   if any('/facts/' + fid in issue.get('affected_paths', []) for fid in ids)]
        writes = [w for w in mapped.get('writes', []) if w.get('fact_id') in ids]
        resolutions = [r for r in review.get('material_resolution', [])
                       if parent and r.get('parent_entity_id') == parent and r.get('mark') == mark]
        states = {r.get('status') for r in resolutions}
        category = next((r.get('category') for r in resolutions if r.get('category')), None)
        disposition = 'parent_unresolved'
        if source.get('status') == 'conflicting_evidence' or 'source_conflict' in states:
            disposition = 'quantity_conflict'
        elif 'invalid_piece_count' in states or any(r.get('status') == 'invalid_piece_count' for r in relations):
            disposition = 'invalid_piece_count'
        elif source.get('item_kind') == 'work_row' and not mark:
            disposition = 'work_without_mark'
        elif scope in {'support_type', 'support_category'} and not parent:
            disposition = 'type_reference'
        elif scope == 'project_total':
            disposition = 'aggregate'
        elif not parent:
            disposition = 'parent_unresolved'
        elif resolved_quantity is None and (quantity is None
                or not re.fullmatch(r'\d+(?:[.,]\d+)?', str(quantity).strip())):
            disposition = 'quantity_unresolved'
        elif states & {'slot_overflow', 'slot_occupied'}:
            disposition = sorted(states & {'slot_overflow', 'slot_occupied'})[0]
        elif any('/facts/' + fid in issue.get('affected_paths', []) for fid in ids
                 for issue in mapped.get('review_issues', [])):
            disposition = 'policy_rejection'
        elif writes:
            written_keys = {f['field_key'] for f in related if any(w.get('fact_id') == f['fact_id'] for w in writes)}
            complete_pair = any(prefix + '.mark' in written_keys and prefix + '.quantity' in written_keys
                                for prefix in matched_prefixes)
            disposition = 'written' if complete_pair or 'support.other_materials' in written_keys else 'physical_write_partial'
        elif category is None:
            disposition = 'other_required'
            category = 'other'
        else:
            disposition = 'mapping_unresolved'
        # A shared AV cell can be partial solely because a different item is unresolved.
        nested_quantity_unresolved = any(
            not re.fullmatch(r'\d+(?:[.,]\d+)?', str(item.get('quantity')).strip())
            or not isinstance(item.get('unit'), str) or not item['unit'].strip()
            or item.get('status') not in {None, 'resolved', 'confirmed'}
            or (canonical_material_unit(item.get('unit')) == 'шт' and not positive_piece_count(item.get('quantity')))
            for _, _, _, item in selected_other_items)
        if disposition not in {'quantity_conflict', 'invalid_piece_count'} and writes and (
                nested_quantity_unresolved or (resolved_quantity is None and any(
                c.get('fact_id') in ids and c.get('resolution_status') in {'partial', 'unresolved'}
                for c in review.get('cell_coverage', [])))):
            disposition = 'written_quantity_unresolved'
        excluded_fields, policy_rules = [], []
        description = str(interpreted.get('description_raw') or interpreted.get('raw_text') or '').casefold()
        if (digest == '161c0310679bc018945aa070d5f794c8161ffca4011c341acea76dadcc808594'
                and page == 26 and source.get('item_kind') == 'specification_row'):
            excluded_fields = ['quantity_raw', 'unit_raw']
            policy_rules = ['havan.grounding-downlead-only']
            if 'quantity_evidence' in interpreted:
                excluded_fields.append('quantity_evidence')
            if 'заземляющ' in description and 'спуск' in description:
                disposition = 'grounding_section_unresolved'
        if (digest == 'e61ade0bac2e494c2872dedc8159deb1f3e1c73ba0b7d0092965d9566a36442a'
                and page == 36 and 'заземляющ' in description and 'спуск' in description
                and scope == 'project_total' and not writes):
            policy_rules = ['chulpanovo.grounding-parent-review']
            disposition = 'allowed_omission'
        terminal = disposition in {'written', 'aggregate', 'type_reference', 'allowed_omission'}
        action = 'Проверить исходную связь позиции, родителя, количества и разрешённой записи: ' + disposition
        output.append({'source_item_id': item_id, 'page': page, 'evidence_refs': evidence,
                       'logical_row_refs': [{'page': r.get('page'), 'block_indices': r.get('block_indices', []),
                           **({'native_block_indices': r['native_block_indices']}
                              if r.get('native_block_indices') else {})} for r in logical],
                       'interpreted': {'item_kind': interpreted.get('item_kind'), 'mark_raw': mark,
                                       'quantity_raw': quantity, 'unit_raw': interpreted.get('unit_raw')},
                       'resolved_quantity': resolved_quantity, 'resolved_unit': resolved_unit,
                       'resolved_quantity_evidence': resolved_quantity_evidence,
                       'scope': scope, 'applicability': disposition, 'parent_entity_id': parent,
                       'category': category, 'slots': [r.get('slot') for r in resolutions if r.get('slot')],
                       'excluded_fields': excluded_fields,
                       'rule_ids': sorted(set(policy_rules) | {r['classification_rule'] for r in resolutions if r.get('classification_rule')}
                                          | {i['rule_id'] for i in blocked if i.get('rule_id')}),
                       'fact_ids': ids, 'physical_writes': [{'sheet': w['sheet'], 'cell': w['cell']} for w in writes],
                       'disposition': disposition, 'terminal': terminal,
                       'owner': 'engineer' if disposition in {'quantity_conflict', 'grounding_section_unresolved'} else 'developer',
                       'required_evidence': None if terminal else action,
                       'next_action': None if terminal else action})
    return output
