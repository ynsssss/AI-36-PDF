"""Explicit offline source review, never a fabricated provider response.

A correction can repair a citation/unit or remove an unsupported line status.
It cannot introduce an entity, field role or literal value absent from a real
stored proposal. Ordinary discovery validation still applies afterwards.
"""
from .llm_batch import _digest


def validate_local_corrections(artifact, records):
    from .discovery import KEYS, validate_discovery_response

    review = artifact.get('local_review')
    if review is None:
        return []
    originals = {
        _digest(item): item
        for item in artifact['items'] + [r['item'] for r in artifact['rejected_items']]
        if isinstance(item, dict) and set(item) == KEYS
    }
    seen = set()
    corrected = []
    for correction in review['corrections']:
        identity = correction['original_item_sha256']
        original = originals.get(identity)
        item = correction['item']
        if original is None or identity in seen:
            raise ValueError('Local correction has no unique original LLM proposal')
        seen.add(identity)
        if any(item[key] != original[key] for key in
               ('entity_type', 'entity_label', 'field_key', 'raw_value')):
            raise ValueError('Local correction cannot change LLM entity, role or literal value')
        if item['existing'] != original['existing'] and not (
            item['entity_type'] == 'line' and item['existing'] == 'unknown'
        ):
            raise ValueError('Local correction cannot invent an object status')
        valid, bad = validate_discovery_response({'items': [item], 'questions': []}, records)
        if bad or not valid['items']:
            raise ValueError('Local correction lacks validated literal evidence')
        corrected.append(correction)
    return corrected


def apply_local_selections(groups, review):
    from dataclasses import replace
    from .rules import resolve_fact_group

    if review is None:
        return groups
    seen = set()
    for selection in review['selections']:
        key = selection['field_key']
        if key in seen or key not in {'project.technical_solutions', 'line.name'}:
            raise ValueError('Duplicate or unsupported local selection')
        seen.add(key)
        matches = [n for n, group in enumerate(groups) if group.field_key == key]
        if len(matches) != 1:
            raise ValueError('Local selection must identify one existing field group')
        group = groups[matches[0]]
        indexes = [n for n, candidate in enumerate(group.candidates)
                   if candidate.raw_value == selection['raw_value']
                   and {p.config['evidence_id'] for p in candidate.provenance}
                   == set(selection['evidence_refs'])]
        if len(indexes) != 1:
            raise ValueError('Local selection has no unique source-bound candidate')
        index = indexes[0]
        candidate = group.candidates[index]
        probe = resolve_fact_group(field_key=key, entity_hint=group.entity_hint,
                                   candidates=(candidate,))
        if probe.resolution_status != 'selected':
            raise ValueError('Local selection cannot bypass source corroboration')
        proof = tuple(replace(p, config={**p.config,
                       'local_selection_reason': selection['reason'],
                       'local_reviewer': review['reviewer']}) for p in candidate.provenance)
        candidates = list(group.candidates)
        candidates[index] = replace(candidate, provenance=proof)
        groups[matches[0]] = replace(group, candidates=tuple(candidates),
            resolution_status='selected', selected_candidate_index=index,
            rule_id='local_review.explicit_source_scope.v1')
    return groups


PROJECT_COLUMNS = {'project.full_title': 'B', 'project.department': 'D',
                   'project.object_code': 'E', 'project.technical_solutions': 'H',
                   'project.supply_chain': 'J'}
LINE_COLUMNS = {'line.kind': 'N', 'line.name': 'O', 'line.nominal_voltage_kv': 'AA'}
SUPPORT_COLUMNS = {'support.object_kind': 'N', 'support.existing_kind': 'I',
                   'support.drawing_label': 'O', 'support.plan_mark': 'P',
                   'support.pole_count': 'T', 'support.pole_mark': 'U', 'support.kind': 'V'}
CONDUCTOR_COLUMNS = {'conductor.mark': 'P', 'line.nominal_voltage_kv': 'AA',
                     'length.route_km': 'AB', 'length.wire_km': 'AC'}


def reviewed_questions(artifact, records, rows, sheet_profile):
    """Retain every original question in an audit ledger; map reviewed targets."""
    from collections import Counter
    from .support_identity import support_number

    review = artifact.get('local_review')
    originals = artifact['questions']
    if review is None:
        return ([{'cells': 'не определено', 'question': q['question'],
                  'sources': sorted({records[r]['page'] for r in q['evidence_refs']})}
                 for q in originals], [])
    if Counter(d['question_sha256'] for d in review['question_decisions']) != Counter(
        _digest(q) for q in originals
    ):
        raise ValueError('Local question decisions must cover every original question exactly')
    original_by_hash = {_digest(q): q for q in originals}
    archive = [{**original_by_hash[d['question_sha256']], **d} for d in review['question_decisions']]
    questions = []
    for q in review['questions']:
        if not set(q['evidence_refs']) <= records.keys():
            raise ValueError('Reviewed question has unknown evidence')
        targets, missing = set(), set()
        label = q['entity_label']
        number = support_number(label)
        if label is not None and number is None:
            raise ValueError('Reviewed question has an invalid local label')
        for field in q['field_keys']:
            if field in SUPPORT_COLUMNS:
                relevant = [r for r in rows if r['entity_id'].startswith('support:')]
                if label is not None:
                    relevant = [r for r in relevant if r['entity_id'].rsplit(':', 1)[1] == number]
                if not relevant:
                    missing.add('строка не создана: ' + (label or 'опоры') + '; раздел «Опоры»')
                col = SUPPORT_COLUMNS[field]
            elif label is not None:
                raise ValueError('Local support label cannot target a line/project field')
            elif field in PROJECT_COLUMNS or field in LINE_COLUMNS:
                relevant = rows[:1]
                col = (PROJECT_COLUMNS | LINE_COLUMNS)[field]
            elif field in CONDUCTOR_COLUMNS:
                relevant = rows[-1:]
                col = CONDUCTOR_COLUMNS[field]
            else:
                raise ValueError('Reviewed question has an unsupported target field')
            for row in relevant:
                cell = f'{col}{row["row"]}'
                if col not in sheet_profile['header_paths'] or cell not in sheet_profile['allowed_write_cells']:
                    raise ValueError('Reviewed question target is outside the registered template')
                targets.add(cell)
        questions.append({'cells': '; '.join(sorted(targets) + sorted(missing)),
                          'question': q['question'], 'field_keys': q['field_keys'],
                          'entity_label': label, 'evidence_refs': q['evidence_refs'],
                          'sources': sorted({records[r]['page'] for r in q['evidence_refs']})})
    return questions, archive
