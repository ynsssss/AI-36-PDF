"""Address coordinate pairs to existing rows, only under explicit complete metadata."""
from collections import defaultdict
import hashlib
from pathlib import Path

from .candidates import _page_spans, _provenance
from .contracts import Candidate
from .decision_rules import load_supplemental_policy
from .mapping import _geometry_errors
from .rules import resolve_fact_group
from .structured_facts import _fact_from_group


def add_coordinate_bindings(extracted, facts, bindings, review, profile, metadata):
    if metadata != facts.get('project_metadata') or _geometry_errors(facts):
        return
    sheet = review['sheet']
    entities = bindings['row_entities'].get(sheet, {})
    pages = {p['page']: p for p in extracted['pages']}
    evidence = defaultdict(list)
    for registered in load_supplemental_policy('coordinate_bindings.v1.json')['bindings']:
        if registered['document_sha256'] != extracted['document']['sha256']:
            continue
        page = pages.get(registered['page'])
        if not page or registered['dpi'] != page.get('render', {}).get('dpi'):
            continue
        render = Path(page.get('render', {}).get('path', ''))
        if not render.is_file() or hashlib.sha256(render.read_bytes()).hexdigest() != registered['render_sha256']:
            continue
        # Reuse only the previously visually verified leader associations.
        # No geometric nearest-label inference or new drawing recognition.
        spans = _page_spans(page)
        matched = {}
        for record in registered['evidence']:
            indices = [index for index, span in enumerate(spans)
                       if span['text'] == record['text']
                       and tuple(span.get('bbox_px') or ()) == tuple(record['bbox_px'])]
            if len(indices) == 1:
                matched[record['role']] = indices[0]
        if set(matched) != {'x', 'y', 'label'}:
            continue
        item = {'page': page['page'], 'block_indices': list(matched.values()),
                'x_raw': spans[matched['x']]['text'].split('=')[1].strip(),
                'y_raw': spans[matched['y']]['text'].split('=')[1].strip()}
        parent = registered['entity_id']
        # Both grammars refer to local plan labels, never operational IDs.
        candidates = [(row, entity) for row, entity in entities.items()
                      if entity == parent or (':local:' in entity
                          and entity.rsplit(':', 1)[1] == parent.rsplit(':', 1)[1])]
        if len(candidates) != 1:
            continue
        row, entity = candidates[0]
        evidence[row, entity].append(item)
    for (row, entity), items in evidence.items():
        for axis, column in [('x', 'R'), ('y', 'S')]:
            key = f'geometry.source_{axis}'
            if any(f['field_key'] == key and f['entity_id'] == entity for f in facts['facts']):
                continue
            candidates = []
            for item in items:
                page = pages[item['page']]
                spans = _page_spans(page)
                proof = tuple(_provenance(extracted['document']['sha256'], page['page'], page, spans[index])
                              for index in item['block_indices'])
                raw = item[axis+'_raw']
                candidates.append(Candidate(raw, raw.replace(',', '.'), None, 'coordinate',
                                             'working_plan', proof, None, None))
            fact = _fact_from_group(resolve_fact_group(field_key=key, entity_hint=entity,
                candidates=candidates, geometry_authorized=True, rule_id='geometry.explicit_metadata_and_plan_parent.v1'))
            facts['facts'].append(fact)
            target = f'{column}{row}'
            sheet_profile = profile['sheets'][sheet]
            if target in sheet_profile['allowed_write_cells']:
                bindings['bindings'].append({'fact_id':fact['fact_id'], 'entity_id':entity,
                    'sheet':sheet, 'cell':target, 'row':int(row), 'row_role':'support',
                    'semantic_header_path':sheet_profile['header_paths'][column]})
