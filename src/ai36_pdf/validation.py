"""Local JSON Schema validation plus cross-record semantic invariants."""

from __future__ import annotations

import json
from datetime import date, datetime
from functools import lru_cache
from importlib.resources import files
from pathlib import Path
from typing import Any, Mapping

from jsonschema import Draft202012Validator
from referencing import Registry, Resource


KINDS = ('extracted_document', 'structured_facts', 'template_profile', 'mapping_trace', 'validation_report', 'customer_decisions', 'project_metadata', 'llm_suggestions', 'object_discovery')


def _load_schema(kind: str) -> dict[str, Any]:
    if kind not in KINDS:
        raise ValueError(f'unknown contract: {kind}')
    try:
        resource = files('ai36_pdf.schemas').joinpath(f'{kind}.schema.json')
    except ModuleNotFoundError:
        resource = Path(__file__).resolve().parents[2] / 'schemas' / f'{kind}.schema.json'
    return json.loads(resource.read_text(encoding='utf-8'))


@lru_cache(maxsize=None)
def _validator(kind: str) -> Draft202012Validator:
    schema = _load_schema(kind)
    Draft202012Validator.check_schema(schema)
    registry = Registry().with_resources(
        (value['$id'], Resource.from_contents(value))
        for value in (_load_schema(name) for name in KINDS)
    )
    return Draft202012Validator(schema, registry=registry)


def _evidence_errors(items: list, metadata: dict, path: str) -> list[str]:
    errors = []
    for index, evidence in enumerate(items):
        prefix = f'{path}/{index}'
        if evidence['document_sha256'] != metadata['sha256']:
            errors.append(f'{prefix}/document_sha256: differs from document')
        page = evidence.get('page')
        if page is not None and page > metadata['page_count']:
            errors.append(f'{prefix}/page: outside document')
    return errors


def _semantic_errors(kind: str, payload: dict) -> list[str]:
    errors = []
    if kind == 'customer_decisions':
        decisions = payload.get('decisions', [])
        answer_numbers = [item.get('answer_number') for item in decisions]
        decision_ids = [item.get('decision_id') for item in decisions]
        if len(set(answer_numbers)) != len(answer_numbers) or set(answer_numbers) != set(range(1, 10)):
            errors.append('/decisions: answer_number must contain each answer 1 through 9 exactly once')
        if len(set(decision_ids)) != len(decision_ids):
            errors.append('/decisions: duplicate decision_id')
        for index, decision in enumerate(decisions):
            rule_ids = decision.get('rule_ids', [])
            rules = decision.get('rules', [])
            actual_rule_ids = [rule.get('rule_id') for rule in rules]
            if len(set(actual_rule_ids)) != len(actual_rule_ids):
                errors.append(f'/decisions/{index}/rules: duplicate rule_id')
            if set(rule_ids) != set(actual_rule_ids):
                errors.append(f'/decisions/{index}/rule_ids: must match the rule records')
        return errors
    if kind == 'project_metadata':
        coordinates = payload.get('coordinates', {})
        if isinstance(coordinates, Mapping):
            zone = coordinates.get('zone')
            if coordinates.get('crs') == 'МСК-16' and not (isinstance(zone, str) and zone.strip()):
                errors.append('/coordinates/zone: required for МСК-16; do not infer it')
            if coordinates.get('crs') == 'WGS-84' and coordinates.get('zone') is not None:
                errors.append('/coordinates/zone: must be null for WGS-84')
        date_value = payload.get('oo.plan_comissioning_date')
        if date_value is not None:
            try:
                if date.fromisoformat(date_value).isoformat() != date_value:
                    errors.append('/oo.plan_comissioning_date: must be a literal ISO calendar date')
            except (TypeError, ValueError):
                errors.append('/oo.plan_comissioning_date: invalid calendar date')
        retrieved_at = payload.get('retrieved_at')
        if isinstance(retrieved_at, str):
            try:
                timestamp = datetime.fromisoformat(retrieved_at.replace('Z', '+00:00'))
                if timestamp.tzinfo is None:
                    errors.append('/retrieved_at: timezone is required')
            except ValueError:
                errors.append('/retrieved_at: invalid date-time')
        return errors
    if kind == 'extracted_document':
        metadata = payload['document']
        if [p.get('page') for p in payload['pages']] != list(range(1, metadata['page_count'] + 1)):
            errors.append('/pages: must cover every document page once in order')
        groups = payload['fact_groups']
    elif kind == 'structured_facts':
        metadata = payload['document']
        project_metadata = payload.get('project_metadata')
        if (project_metadata is not None
                and project_metadata.get('source_document_sha256') != metadata['sha256']):
            errors.append('/project_metadata/source_document_sha256: differs from document')
        groups = payload['facts']
        ids = [fact['fact_id'] for fact in groups]
        if len(set(ids)) != len(ids):
            errors.append('/facts: duplicate fact_id')
        derivations = {item['derivation_id']: item for item in payload['derivations']}
        if len(derivations) != len(payload['derivations']):
            errors.append('/derivations: duplicate derivation_id')
        if 'entities' in payload:
            entities = payload['entities']
            entity_ids = [entity['entity_id'] for entity in entities]
            if len(set(entity_ids)) != len(entity_ids):
                errors.append('/entities: duplicate entity_id')
            entity_by_id = {entity['entity_id']: entity for entity in entities}
            for index, entity in enumerate(entities):
                prefix = f'/entities/{index}'
                if entity['document_sha256'] != metadata['sha256']:
                    errors.append(f'{prefix}/document_sha256: differs from document')
                parent_id = entity.get('parent_entity_id')
                if parent_id is not None and parent_id not in entity_by_id:
                    errors.append(f'{prefix}/parent_entity_id: does not identify an entity')
                seen = {entity['entity_id']}
                cursor = parent_id
                while cursor is not None and cursor in entity_by_id:
                    if cursor in seen:
                        errors.append(f'{prefix}/parent_entity_id: entity parent cycle')
                        break
                    seen.add(cursor)
                    cursor = entity_by_id[cursor].get('parent_entity_id')
            for index, fact in enumerate(groups):
                entity_id = fact.get('entity_id')
                if entity_id is not None and entity_id not in entity_by_id:
                    errors.append(f'/facts/{index}/entity_id: does not identify an entity')
        for index, fact in enumerate(groups):
            prefix = f'/facts/{index}'
            value = fact['normalized_value']
            if value is not None and not fact['provenance']:
                errors.append(f'{prefix}/provenance: non-null value needs evidence')
            if fact['status'] in ('unresolved', 'not_found', 'conflict') and value is not None:
                errors.append(f'{prefix}/normalized_value: unresolved values must be null')
            if fact['status'] in ('present', 'derived') and value is None:
                errors.append(f'{prefix}/normalized_value: writable fact must have value')
            if fact['status'] == 'derived':
                derivation = derivations.get(fact.get('derivation_id'))
                if derivation is None or derivation['output_value'] != value:
                    errors.append(f'{prefix}/derivation_id: missing or inconsistent derivation')
            errors.extend(_evidence_errors(fact['provenance'], metadata, prefix + '/provenance'))
    else:
        return errors
    for index, group in enumerate(groups):
        prefix = f'/{"facts" if kind == "structured_facts" else "fact_groups"}/{index}'
        resolution = group.get('resolution', {})
        status = resolution.get('status')
        candidates = group['candidates']
        selected = resolution.get('selected_candidate_index')
        if status == 'not_found' and not resolution.get('searched_source_ids'):
            errors.append(f'{prefix}/resolution/searched_source_ids: required for not_found')
        if status == 'conflict' and len(candidates) < 2:
            errors.append(f'{prefix}/candidates: conflict needs at least two candidates')
        if selected is not None and not 0 <= selected < len(candidates):
            errors.append(f'{prefix}/resolution/selected_candidate_index: outside candidates')
        if status == 'selected' and selected is None and group.get('status') != 'derived':
            errors.append(f'{prefix}/resolution/selected_candidate_index: selection required')
        for ci, candidate in enumerate(candidates):
            errors.extend(_evidence_errors(candidate['provenance'], metadata, f'{prefix}/candidates/{ci}/provenance'))
    return errors


def validate_payload(kind: str, payload: Any) -> list[str]:
    """Return stable path-qualified errors, without network schema resolution."""
    errors = []
    for error in _validator(kind).iter_errors(payload):
        path = '/' + '/'.join(str(part) for part in error.absolute_path)
        errors.append(f'{path}: {error.message}')
    if not errors:
        errors.extend(_semantic_errors(kind, payload))
    return sorted(errors)


def require_valid(kind: str, payload: Any) -> None:
    errors = validate_payload(kind, payload)
    if errors:
        raise ValueError(f'{kind} contract invalid: ' + '; '.join(errors))
