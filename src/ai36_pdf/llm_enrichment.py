"""Turn a narrow subset of source-quoted LLM proposals into normal candidates.

The model is never an independent OCR engine or an authority for engineering
numbers, catalogue classes, operational identities or material allocation.
"""
from __future__ import annotations

from collections import defaultdict
import re

from .contracts import Candidate, Provenance
from .llm_suggestions import build_evidence_records, validate_suggestions
from .rules import resolve_fact_group


# No coordinates, dates, climate numbers, lengths, quantities or parent links.
# Other proposals remain in the LLM review artifact, not writable facts.
PROJECT_TEXT_FIELDS = frozenset({
    'project.full_title', 'project.department', 'project.technical_solutions',
    'project.supply_chain',
})


def _text(value):
    return re.sub(r'\s+', ' ', value).strip()


def candidate_groups_from_suggestions(extracted, suggestions, *, project_entity_id):
    records = {r['evidence_id']:r for r in build_evidence_records(extracted)}
    digest = extracted['document']['sha256']
    if suggestions.get('source_document_sha256') != digest:
        raise ValueError('LLM suggestions belong to another document')
    validate_suggestions({k:suggestions[k] for k in ('suggestions','unresolved_questions')},
                         records, digest, suggestions['model'])
    pages = {p['page']:p for p in extracted['pages']}
    candidates = defaultdict(list)
    report = {'accepted':[], 'rejected':[]}
    for index, item in enumerate(suggestions['suggestions']):
        key = item['field_key']
        reason = None
        if key not in PROJECT_TEXT_FIELDS:
            reason = 'field_requires_domain_review'
        elif item['uncertainty'] != 'low':
            reason = 'model_uncertainty'
        elif item['unit'] is not None:
            reason = 'unexpected_unit_for_text'
        raw = _text(item['raw_value'])
        cited = [records[ref] for ref in item['evidence_refs']]
        # No arbitrary concatenation across records: each cited block must
        # actually contain the quoted value, not only be a valid reference ID.
        matches = [r for r in cited if raw and raw in _text(r['text'])]
        if not reason and len(matches) != len(cited):
            reason = 'quotation_not_in_every_cited_source'
        if reason:
            report['rejected'].append({'suggestion_index':index,'field_key':key,'reason':reason})
            continue
        proof = []
        for record in matches:
            page = pages[record['page']]
            source = record['source']
            data = page[source]
            block = (data.get('blocks') or [])[record['block_index']] if record['block_index'] is not None else {}
            box = block.get('bbox_px')
            proof.append(Provenance(digest, record['page'], tuple(box) if box else None,
                'direct_text' if source == 'native_text' else 'ocr',
                data.get('engine') or ('PyMuPDF' if source == 'native_text' else 'OCR'),
                {'llm_provider':'openrouter','llm_model':suggestions['model'],
                 'evidence_id':record['evidence_id'],'rule_id':'llm.verbatim_project_text.v1'},
                page.get('render',{}).get('dpi')))
        candidates[key].append(Candidate(item['raw_value'],raw,None,'text','document_text',
                                        tuple(proof),None,None))
        report['accepted'].append({'suggestion_index':index,'field_key':key,
                                   'entity_id':project_entity_id})
    groups = [resolve_fact_group(field_key=key,entity_hint=project_entity_id,candidates=values,
                                 rule_id='llm.verbatim_project_text.v1')
              for key, values in sorted(candidates.items())]
    return groups, report
