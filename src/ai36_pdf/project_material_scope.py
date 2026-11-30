"""Apply reviewed installation scope to the material appendix, not to base facts."""
import json
import re


def _unique(rows, **keys):
    hits = [row for row in rows if all(row.get(k) == v for k, v in keys.items())]
    if len(hits) != 1:
        raise ValueError('Material scope correction: expected one match for '+str(keys))
    return hits[0]


def _checked_refs(record, index):
    """Resolve the saved join's literal blocks in their original page/engine namespace."""
    method = record['evidence_source']
    refs = set()
    for block in record['source_blocks']:
        # Reconstructed native rows use native_block_index/raw_text; the
        # saved applicability fragments use index/text in either namespace.
        number, text = ('native_block_index', 'raw_text') if 'native_block_index' in block else ('index', 'text')
        ref = f'p{record["page"]}:{method}:{block[number]}'
        if index.get(ref, {}).get('text') != block[text]:
            raise ValueError('Material scope correction: saved proof does not match '+ref)
        refs.add(ref)
    return refs


def _corrections(base, index, corrections, digest):
    scopes = {}
    for review in corrections:
        parent = review['parent_entity_id']
        write = _unique(base, fact_id=review['base_fact_id'], field_key='support.other_materials')
        packed = json.loads(write['value'])
        if not parent or (write['entity_id'], write['row_entity_id'], packed['parent_entity_id']) != (parent,)*3:
            raise ValueError('Material scope correction: wrong base parent')
        label = _unique(base, field_key='support.drawing_label', entity_id=parent,
                        sheet=write['sheet'], row=write['row'])['value']
        entity = review['cabinet_entity_id']
        cabinet = _unique(base, field_key='equipment.mark', entity_id=entity, row_role='equipment', sheet=write['sheet'])
        count = _unique(base, field_key='equipment.quantity', entity_id=entity, row_role='equipment',
                        sheet=cabinet['sheet'], row=cabinet['row'])
        title, work, plan, support = (review[k] for k in ('cabinet_ref', 'installation_ref', 'plan_ref', 'support_ref'))
        mark = cabinet['value']
        mark_pattern = r'(?<![\w-])'+re.escape(mark)+r'(?![\w-])'
        if (count['value'] != 1 or not mark or not re.fullmatch(r'№\d+', label)
                or not all(ref in index for ref in (title, work, plan, support))
                or index[support]['text'].strip() != label
                or 'ВЩУ' not in index[plan]['text']
                or not re.search(mark_pattern, index[title]['text'])
                or not any(p.get('document_sha256') == digest and p['config'].get('evidence_id') == title
                           for p in cabinet.get('provenance', []))):
            raise ValueError('Material scope correction: cabinet, count or mounting evidence mismatch')

        # The receipt pins the original base trace. Reuse only its existing, item-specific
        # verified standard-application proof; nearby same-page blocks do not qualify.
        joins = [p['config']['relation_evidence'] for p in write.get('provenance', [])
                 if p.get('document_sha256') == digest
                 and p['config'].get('relation_type') == 'verified_standard_application_join']
        if not review['items']:
            raise ValueError('Material scope correction: no material items selected')
        for selection in review['items']:
            item = _unique(packed['items'], mark_raw=selection['mark'])
            key = (write['sheet'], write['cell'], item['mark_raw'])
            if key in scopes:
                raise ValueError('Material scope correction: duplicate correction for '+str(key))
            proofs = []
            for join in joins:
                rows = [r for r in join if r.get('mark_raw') == item['mark_raw']
                        and r.get('raw_text') in item.get('raw_labels', [])]
                if not rows or join in proofs:
                    continue
                if (len(rows) == 1 and set(selection['refs']) == _checked_refs(rows[0], index)
                        and any(title in _checked_refs(r, index) for r in join if r.get('evidence_source') == 'native_text')
                        and any(r.get('purpose') == 'project_cabinet_installation_count'
                                and r.get('document_sha256') == digest and r.get('quantity') == count['value']
                                and r.get('unit') == 'шт' and re.search(mark_pattern, r.get('literal_text', ''))
                                and work in _checked_refs(r, index) for r in join)
                        and any(r.get('association_type') == 'shared_leader_endpoint'
                                and r.get('document_sha256') == digest and r.get('object_role') == 'cabinet_installation'
                                and r.get('parent_reference') == 'support:plan:'+label[1:]
                                and {plan, support} <= _checked_refs(r, index) for r in join)):
                    proofs.append(join)
            if len(proofs) != 1:
                raise ValueError('Material scope correction: expected one saved proof for '+item['mark_raw'])
            scopes[key] = f'Один монтаж ВЩУ ({mark}) на опоре {label}'
    return scopes


def base_material_rows(base, index, corrections, digest):
    scopes = _corrections(base, index, corrections, digest)
    rows = []
    for w in base:
        if w['field_key'] != 'support.other_materials':
            continue
        owner = next((str(a['value']) for a in base if a['sheet'] == w['sheet'] and a['row'] == w['row']
                      and a['field_key'] == 'support.drawing_label'), None)
        link = w['sheet']+'!'+w['cell']
        for item in json.loads(w['value'])['items']:
            scope = scopes.get((w['sheet'], w['cell'], item['mark_raw']),
                               'Опора '+owner if owner else 'См. строку основного листа')
            rows.append([scope, item.get('category') or 'Прочее', item['mark_raw'], item.get('quantity'),
                         item.get('unit'), ', '.join(map(str, item.get('source_pages', []))),
                         item.get('quantity_basis') or item.get('status'), link])
    return rows
