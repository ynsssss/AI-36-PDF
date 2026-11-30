"""Join quoted classifications to already proven plan parents and quantities.

No aggregate LLM quantity is distributed. The shared mapper still owns policy
and customer-decision gates, including page-24/page-27 restrictions.
"""
from __future__ import annotations

from collections import defaultdict
import copy
import json
import re

from .contracts import Candidate, Provenance
from .llm_suggestions import build_evidence_records
from .rules import resolve_fact_group
from .structured_facts import _fact_from_group
from .validation import require_valid

CATEGORY_PREFIXES = {
    'traverse':'траверсы', 'coupling':'арматура сцепная',
    'supporting':'арматура поддерживающая', 'tension':'арматура натяжная',
    'connection':'арматура соединительная', 'contact':'арматура контактная',
    'fastening':'арматура крепежная', 'insulator':'изолятор', 'guys':'оттяжки',
}
DESCRIPTION_PATTERNS = {
    'traverse':r'траверс', 'coupling':r'сцепн|ушк[аои]|скоб|серьг|коромысл',
    'supporting':r'поддерживающ|промежуточн\w*\s+подвес',
    'tension':r'натяжн|(?:анкерн\w*\s+(?:зажим|кронштейн)|(?:зажим|кронштейн)\w*\s+анкерн)',
    'connection':r'соединител|стыков', 'contact':r'ответвительн|заземляющ\w*\s+зажим',
    'guys':r'оттяжк',
}


def _mark(raw):
    return re.sub(r'\s+','',raw or '').upper()


def _text(raw):
    return re.sub(r'\s+',' ',raw or '').strip()


def _categories(text):
    return {category for category,pattern in DESCRIPTION_PATTERNS.items() if re.search(pattern,text,re.I)}


def _foreign_mark(text, mark):
    # Reject an explicitly different alphanumeric product designation. Numeric
    # ratings alone are not marks; standards and dimensional units are excluded.
    own_mark = re.compile(r'(?<!\w)' + r'\s*'.join(re.escape(char) for char in mark) + r'(?!\w)', re.I)
    own_spans = [match.span() for match in own_mark.finditer(text)]
    for token in re.finditer(r'(?<!\w)([A-ZА-ЯЁ]{1,4})\s*-?\s*\d+(?:[-.]\d+)*(?!\w)', text.upper()):
        if any(start <= token.start() and token.end() <= end for start, end in own_spans):
            continue
        if token[1] in {'ГОСТ','ОСТ','ТУ','СТО','ММ','М','КВ'}:
            continue
        if _mark(token[0]) != mark:
            return True
    return False


def _association(item, mark, category, cited, pages, logical_rows):
    """Prove a local noun-phrase or a parsed, aligned mark/description row."""
    description = _text(item['description_raw'])
    token = r'(?<!\w)' + r'\s*'.join(re.escape(c) for c in mark) + r'(?!\w)'
    for record in cited:
        # A block can contain several products; co-citation/co-occurrence alone
        # is not a relationship. Keep sentence/semicolon boundaries intact.
        for clause in re.split(r'[;\n]+|(?<=[.!?])\s+', record['text']):
            clause = _text(clause)
            if (description not in clause or _categories(clause) != {category}
                    or _foreign_mark(clause, mark)):
                continue
            if re.search(token, description, re.I) or re.search(
                    re.escape(description) + r'[\s:–—-]*' + token, clause, re.I):
                return 'inline_product_phrase', [record]
    for row in logical_rows:
        if (row.get('status') not in {'readable','numeric_consensus_verified','category_values_numeric_verified'}
                or _mark(row.get('mark_raw')) != mark
                or description not in _text(row.get('description_raw'))
                or _foreign_mark(row.get('description_raw') or '', mark)
                or _categories(row.get('description_raw') or '') != {category}):
            continue
        from .material_source_view import material_source_spans
        source = row.get('evidence_source', 'ocr')
        indices = set(row.get('native_block_indices' if source == 'native_text' else 'block_indices', []))
        spans = material_source_spans(pages[row['page']], source)
        records = [r for r in cited if r['page'] == row['page'] and r['source'] == source
                   and r['block_index'] in indices and r['block_index'] in spans]
        if source == 'native_text' and row.get('composite_proof', {}).get('kind') in {
                'native_specification_block_lines', 'native_specification_split_blocks'}:
            from .logical_engineering_rows import reconstruct_engineering_rows
            # Reconstruct from source again: supplied offsets/row labels alone
            # must never authorize borrowing a neighbouring product.
            verified = reconstruct_engineering_rows({'pages': [pages[row['page']]]})['rows']
            if (not any(all(row.get(key) == value for key, value in candidate.items())
                        for candidate in verified)
                    or not indices.issubset({r['block_index'] for r in records})):
                continue
            return 'native_composite_table_row', [r for r in records if r['block_index'] in indices]
        marks = [r for r in records if re.search(token,r['text'],re.I)]
        descriptions = [r for r in records if description in _text(r['text'])]
        for mark_record in marks:
            for desc_record in descriptions:
                if mark_record['block_index'] == desc_record['block_index']:
                    continue  # Other same-block relationships need the phrase test.
                a = spans[mark_record['block_index']]['bbox_px']
                b = spans[desc_record['block_index']]['bbox_px']
                if a and b and min(a[3],b[3]) > max(a[1],b[1]):
                    return 'aligned_logical_table_row', [mark_record, desc_record]
    return None, []


def canonical_material_unit(unit):
    """Only the already supported piece spellings share a comparison form."""
    return 'шт' if unit in ('шт', 'шт.') else unit


def positive_piece_count(value):
    """The registered count slots require positive integers, not lengths."""
    from decimal import Decimal, InvalidOperation
    if isinstance(value, bool):
        return False
    try:
        count = Decimal(str(value).replace(',', '.'))
    except InvalidOperation:
        return False
    return count.is_finite() and count > 0 and count == count.to_integral_value()


def category_of_header(header):
    # Per-sheet profiles may register either the short category name
    # ("Траверсы"), the full path with the object-section prefix, or a
    # "category / марка" pair. Scan every path segment for one category.
    segments = [_text(part).casefold().replace('ё', 'е')
                for part in _text(header).split(' / ')]
    matches = {key for key, prefix in CATEGORY_PREFIXES.items() for value in segments
               if value == prefix or value.startswith(prefix + ' (')}
    return next(iter(matches)) if len(matches) == 1 else None


def material_target(field_key, sheet_profile):
    match=re.fullmatch(r'material\.(\w+)\.([1-9]\d*)\.(mark|quantity)',str(field_key))
    if not match or match[1] not in CATEGORY_PREFIXES:
        return None
    for group in sheet_profile.get('material_slot_groups',[]):
        if group['status']!='confirmed' or category_of_header(group['category_name'])!=match[1]:
            continue
        for slot in group['slots']:
            if slot['slot_number']==int(match[2]):
                return slot[match[3]+'_column'],slot[match[3]+'_header_path']
    return None


def plan_material_bindings(extracted, facts, bindings, review, profile, semantics=None):
    if semantics is not None and semantics['source_document_sha256']!=extracted['document']['sha256']:
        raise ValueError('Engineering semantics belongs to another PDF')
    from .engineering_semantics import (MAX_ENTRIES, MAX_RESPONSE_BYTES, PROVIDERS, UnprovenEngineeringParent,
                                        engineering_parent_map, validate_engineering_result)
    from .support_identity import engineering_parent_context
    required = {'schema_version','source_document_sha256','provider','model','items','questions'}
    if semantics is not None:
        if (set(semantics) not in (required, required|{'rejected_items'})
                or semantics['schema_version'] != '1.0.0' or semantics['provider'] not in PROVIDERS
                or not isinstance(semantics['model'], str) or not semantics['model']):
            raise ValueError('Invalid engineering artifact envelope')
    records={r['evidence_id']:r for r in build_evidence_records(extracted)}
    parent_context = engineering_parent_context(facts, review)
    accepted, parent_audit = [], []
    evidence = list(records.values())
    if semantics is not None:
        if len(json.dumps(semantics, ensure_ascii=False, allow_nan=False).encode()) > MAX_RESPONSE_BYTES:
            raise ValueError('response too large')
        items = semantics['items']
        if not isinstance(items, list) or len(items) > MAX_ENTRIES:
            raise ValueError('invalid response list')
        validate_engineering_result({'items': [], 'questions': semantics['questions']}, evidence, parent_context)
        for index, item in enumerate(items):
            try:
                validate_engineering_result({'items': [item], 'questions': []}, evidence, parent_context)
            except UnprovenEngineeringParent:
                parent_audit.extend({'item_index': index, **result}
                                    for result in engineering_parent_map([item], parent_context, evidence))
                continue
            resolved = engineering_parent_map([item], parent_context, evidence)
            parent_audit.extend({'item_index': index, **result} for result in resolved)
            accepted.append((index, item, resolved[0]['canonical'] if resolved else None))
    facts,bindings,review=copy.deepcopy((facts,bindings,review))
    pages={p['page']:p for p in extracted['pages']}
    classified=defaultdict(list)
    known_plan_marks = {_mark(r['mark']) for r in review.get('plan_bound_materials',[])}
    rejected=[]
    for index,item,canonical_parent in accepted:
        mark=_mark(item['mark_raw'])
        if item['mark_raw'] is None:
            matches = {known for known in known_plan_marks if known and re.search(
                r'(?<!\w)' + r'\s*'.join(re.escape(c) for c in known) + r'(?!\w)',
                item['description_raw'], re.I)}
            if len(matches) == 1:
                mark = next(iter(matches))
        refs=item['evidence_refs']
        if not refs or any(ref not in records for ref in refs):
            raise ValueError('Engineering item cites unknown evidence')
        cited=[records[ref] for ref in refs]
        source=_text(' '.join(r['text'] for r in cited))
        if not _text(item['description_raw']) or _text(item['description_raw']) not in source:
            raise ValueError('Engineering description is not a source quotation')
        if item['mark_raw'] is not None and _text(item['mark_raw']) not in source:
            raise ValueError('Engineering mark is not a source quotation')
        categories = _categories(item['description_raw'])
        if mark and len(categories)==1 and item['category'] in categories:
            rule, associated = _association(item, mark, item['category'], cited, pages,
                                            review.get('logical_engineering_rows',[]))
            if rule:
                classified[mark].append((item['category'],index,associated,canonical_parent))
            else:
                rejected.append({'item_index':index,'mark':item['mark_raw'],
                                 'status':'association_unresolved',
                                 'reason':'mark_description_relation_unproven'})
        else:
            rejected.append({'item_index':index,'mark':item['mark_raw'],
                             'status':'category_unresolved'})
    sheet=review['sheet']
    sheet_profile=profile['sheets'][sheet]
    rows={r['entity_id']:r['row'] for r in review['rows']}
    occupied={(b['sheet'],b['cell']) for b in bindings['bindings']}
    provenance_by_parent={f['entity_id']:f for f in facts['facts']
        if f['field_key']=='support.other_materials' and f['status']=='present'}
    resolution=[]
    used_marks=set()
    ordinal=defaultdict(int)
    for bound in sorted(review.get('plan_bound_materials',[]),key=lambda r:(r['entity_id'],r['mark'])):
        entity=bound['entity_id']; mark=_mark(bound['mark'])
        row=rows.get(entity)
        source_fact=provenance_by_parent.get(entity)
        status='category_unresolved'
        choices=[choice for choice in classified.get(mark,[]) if choice[3] in (None, entity)]
        categories={c[0] for c in choices}
        from .example_materials import example_mapping
        example = example_mapping(bound['mark'])
        if example is not None:
            categories.add(example['category'])
        entry={'parent_entity_id':entity,'mark':bound['mark'],'quantity':bound['quantity'],
               'unit':bound['unit'],'item_indices':[c[1] for c in choices],
               'classification_rule': ('materials.exact-example-mappings' if example else
                                       'material.explicit_description_and_plan.v1')}
        resolution.append(entry)
        if not row or not source_fact:
            entry['status']='parent_unresolved'; continue
        # A review record alone is not proof: match the selected plan fact too.
        selected=json.loads(source_fact['normalized_value'])
        from .example_materials import normalize_example_mark
        matching=[i for i in selected.get('items',[]) if (
                      normalize_example_mark(i.get('mark_raw')) == normalize_example_mark(bound['mark'])
                      if example else _mark(i.get('mark_raw'))==mark)
                  and i.get('quantity')==bound['quantity'] and i.get('unit')==bound['unit']]
        if selected.get('parent_entity_id')!=entity or len(matching)!=1:
            entry['status']='parent_unresolved'; continue
        if len(categories)>1:
            entry['status']='source_conflict'; continue
        if len(categories)!=1:
            entry['status']=status; continue
        category=next(iter(categories))
        # Registered slots have a piece-count contract, not a unit column.
        # Other retains the literal unit until a versioned reader contract exists.
        if canonical_material_unit(bound['unit']) != 'шт':
            entry.update(status='unit_not_supported_by_slot', category=category)
            continue
        if not positive_piece_count(bound['quantity']):
            entry.update(status='invalid_piece_count', category=category)
            continue
        used_marks.add(mark)
        ordinal[entity,category]+=1
        slot=ordinal[entity,category]
        targets={kind:material_target(f'material.{category}.{slot}.{kind}',sheet_profile)
                 for kind in ('mark','quantity')}
        if not all(targets.values()):
            entry['status']='slot_overflow'; continue
        if any((sheet,f'{target[0]}{row}') in occupied for target in targets.values()):
            entry['status']='slot_occupied'; continue
        proof=[Provenance(**p) for p in source_fact['provenance']]
        if example:
            proof.append(Provenance(extracted['document']['sha256'], None, None,
                'approved_example_mapping', 'AI36ExampleDictionary',
                {'rule_id': example['rule_id'], 'source_workbook_evidence': example['evidence']}, None))
        for _,_,cited,_ in choices:
            for record in cited:
                page=pages[record['page']]; data=page[record['source']]
                block=data['blocks'][record['block_index']] if record['block_index'] is not None else {}
                proof.append(Provenance(extracted['document']['sha256'],record['page'],
                    block.get('bbox_px'),'direct_text' if record['source']=='native_text' else 'ocr',
                    data.get('engine') or record['source'],
                    {'rule_id':'material.explicit_description_and_plan.v1','evidence_id':record['evidence_id'],
                     'llm_model':semantics['model']},page.get('render',{}).get('dpi')))
        for kind,value in [('mark',bound['mark']),('quantity',bound['quantity'])]:
            key=f'material.{category}.{slot}.{kind}'
            candidate=Candidate(value,value,bound['unit'] if kind=='quantity' else None,
                'material_'+kind,'plan_callout',tuple(proof),None,None)
            group=resolve_fact_group(field_key=key,entity_hint=entity,candidates=[candidate],
                                     rule_id='material.explicit_description_and_plan.v1')
            fact=_fact_from_group(group)
            if any(f['fact_id']==fact['fact_id'] for f in facts['facts']):
                raise ValueError('Duplicate material fact ID')
            facts['facts'].append(fact)
            column,header=targets[kind]
            cell=f'{column}{row}'
            bindings['bindings'].append({'fact_id':fact['fact_id'],'entity_id':entity,
                'sheet':sheet,'cell':cell,'row':row,'row_role':'support','semantic_header_path':header})
            occupied.add((sheet,cell))
        entry.update(status='candidate_for_mapper',category=category,slot=slot)
    for mark,choices in sorted(classified.items()):
        if mark not in used_marks and not any(_mark(r['mark'])==mark for r in resolution):
            resolution.append({'mark':mark,'parent_entity_id':None,'quantity':None,
                'status':'parent_unresolved','item_indices':[c[1] for c in choices]})
    review['material_resolution']=resolution+rejected
    if semantics is not None:
        review['engineering_semantics']=semantics
        review['engineering_parent_resolutions']=parent_audit
    require_valid('structured_facts',facts)
    return facts,bindings,review


def reconcile_other_materials(facts, bindings, mapped):
    """Derive AV remainder only from successful atomic slot writes; keep raw candidates."""
    import hashlib
    from copy import deepcopy

    slots = defaultdict(dict)
    for write in mapped['writes']:
        match = re.fullmatch(r'material\.(\w+)\.([1-9]\d*)\.(mark|quantity)', write.get('field_key', ''))
        if match:
            slots[write['entity_id'], match[1], match[2]][match[3]] = write
    changed = False
    for fact in facts['facts']:
        if fact['field_key'] != 'support.other_materials' or fact['status'] not in {'present', 'derived'}:
            continue
        payload = json.loads(fact['normalized_value'])
        source_payload = deepcopy(payload)
        pairs = [slot for (entity, _, _), slot in slots.items()
                 if entity == fact['entity_id'] and set(slot) == {'mark', 'quantity'}]
        remaining = [item for item in payload.get('items', []) if not any(
            item.get('mark_raw') == slot['mark']['value'] and item.get('quantity') == slot['quantity']['value']
            and item.get('unit') in {'шт', 'шт.'} for slot in pairs)]
        if remaining == payload.get('items'):
            continue
        changed = True
        payload['items'] = remaining
        fact['normalized_value'] = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        fact['status'] = 'derived' if remaining else 'not_applicable'
        formula_id = 'material.successfully_mapped_remainder.v1'
        inputs = {'fact_id': fact['fact_id'], 'entity_id': fact['entity_id'],
                  'source_payload': source_payload,
                  'source_derivation_id': fact.get('derivation_id'),
                  'successful_atomic_pairs': sorted(deepcopy(pairs),
                      key=lambda pair: json.dumps(pair, ensure_ascii=False, sort_keys=True))}
        digest = hashlib.sha256(json.dumps(
            {'inputs': inputs, 'output_value': fact['normalized_value']},
            ensure_ascii=False, sort_keys=True).encode('utf-8')).hexdigest()
        fact['derivation_id'] = f'{formula_id}:{digest}'
        record = {'derivation_id': fact['derivation_id'], 'formula_id': formula_id,
                  'formula_version': '1.0',
                  'expression': 'source_payload.items minus successfully mapped atomic mark/quantity pairs',
                  'inputs': inputs, 'output_value': fact['normalized_value'],
                  'output_unit': fact.get('unit') or ''}
        if not any(d['derivation_id'] == record['derivation_id'] for d in facts['derivations']):
            facts['derivations'].append(record)
        if not remaining:
            bindings['bindings'][:] = [binding for binding in bindings['bindings'] if binding['fact_id'] != fact['fact_id']]
    return changed

