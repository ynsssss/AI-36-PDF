"""Bounded table-local work quantities and model provenance references.

The typed facts themselves come from native ВОР rows in
``project_document_facts._vor_facts``.  This module only reconciles a saved
model proposal to an already-proven row: it may add a citation/provenance
reference, but it never creates a fact, changes a value/unit, promotes a model
owner to a proven object, or raises the exported count.
"""
from __future__ import annotations

import hashlib
import json
import re

from .project_document_facts import _amount, _vor_unit

ROLE = 'work.table_quantity'


def _norm(text):
    return re.sub(r'\s+', ' ', text or '').strip().casefold().replace('ё', 'е')


def _raw_quantity(raw):
    match = re.fullmatch(r'\s*(\d+(?:[.,]\d+)?)\s*([^\s]+)\s*', raw or '')
    if not match:
        return None
    unit = _vor_unit(match.group(2))
    if not unit:
        return None
    value = _amount(match.group(1), integer=(unit == 'шт'))
    return (value, unit) if value is not None else None


def attach_model_references(facts, review):
    """Attach model proposals to exact, locally proven ВОР rows.

    Matching requires all three: exact normalized field/name, exact parsed
    value+unit, and at least one shared source reference.  A model owner is
    recorded as rejected, never used as proof.
    """
    matched = 0
    rejected_owners = []
    ambiguous = []
    for entry in review or ():
        item = entry.get('item') if isinstance(entry, dict) else None
        if not isinstance(item, dict):
            continue
        proposal_id = entry.get('proposal_id') or f"p{entry.get('position')}"
        field = _norm(item.get('field'))
        quantity = _raw_quantity(item.get('raw'))
        refs = set(item.get('refs') or ())
        if not field or quantity is None or not refs:
            continue
        candidates = [fact for fact in facts
                      if fact.get('role') == ROLE
                      and _norm(fact.get('field')) == field
                      and fact.get('value') is not None
                      and (fact.get('value'), fact.get('unit')) == quantity
                      and refs and refs <= set(fact['proof']['row_refs'])]
        if len(candidates) != 1:
            if candidates:
                ambiguous.append({'proposal_id': proposal_id, 'candidates': len(candidates),
                                  'field': item.get('field'), 'raw': item.get('raw')})
            continue
        fact = candidates[0]
        fact.setdefault('model_refs', [])
        if any(ref.get('proposal_id') == proposal_id for ref in fact['model_refs']):
            continue
        owner_claimed = item.get('owner_id')
        fact['model_refs'].append({
            'proposal_id': proposal_id,
            'position': entry.get('position'),
            'batch_request_sha256': entry.get('batch_request_sha256'),
            'owner_claimed': owner_claimed,
            'owner_accepted': False,
            'role': 'additional_reference_only',
            'note': 'Строка уже доказана локально; предложение модели добавлено только как ссылка.',
        })
        base_condition = fact.get('condition') or ''
        if 'Модель:' not in base_condition:
            fact['condition'] = (base_condition + '; ' if base_condition else '') + \
                'Модель: только дополнительная ссылка; owner модели не доказан.'
        matched += 1
        if owner_claimed is not None:
            rejected_owners.append({
                'proposal_id': proposal_id,
                'fact_owner_id': fact['owner_id'],
                'owner_claimed': owner_claimed,
                'reason': 'Модельный route/owner не является доказательством для строки ведомости; '
                          'владелец факта — ведомость/раздел/позиция.',
            })
    canonical = []
    for fact in sorted((f for f in facts if f.get('role') == ROLE), key=lambda f: f['owner_id']):
        canonical.append({
            'owner_id': fact['owner_id'], 'field': fact.get('field'), 'value': fact.get('value'),
            'unit': fact.get('unit'), 'refs': sorted(fact.get('refs') or ()),
            'model_refs': sorted(ref.get('proposal_id') for ref in fact.get('model_refs', [])),
        })
    identity = hashlib.sha256(json.dumps(canonical, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    return facts, {
        'role': ROLE,
        'facts': len(canonical),
        'matched_model_refs': matched,
        'rejected_owners': rejected_owners,
        'ambiguous_model_refs': ambiguous,
        'identity': identity,
    }
