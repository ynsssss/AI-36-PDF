"""Completion identity tests use temporary inputs, never the working registry."""

import json
from pathlib import Path
from typing import Any

import pytest


def fixture_inputs(tmp_path) -> tuple[dict[str, Any], Path]:
    code = tmp_path / 'ai36_pdf'
    code.mkdir()
    (code / '__init__.py').write_text('')
    (code / 'completion.py').write_text('VALUE = 1\n')
    schemas = tmp_path / 'schemas'
    schemas.mkdir()
    (schemas / 'example.schema.json').write_text('{"type": "object"}')
    policy = tmp_path / 'policy.json'
    policy.write_text('{"decisions": [], "version": 1}')
    return dict(code_root=code, schema_root=schemas,
                policy_loader=lambda: json.loads(policy.read_text())), policy


def test_stable_identity_is_json_serializable_and_location_independent(tmp_path):
    from ai36_pdf.completion_identity import completion_identity

    inputs, policy = fixture_inputs(tmp_path)
    first = completion_identity(**inputs)
    policy.write_text('{"version": 1, "decisions": []}')
    assert first == completion_identity(**inputs)
    assert json.loads(json.dumps(first)) == first
    assert str(tmp_path) not in json.dumps(first)
    assert len(first['customer_decisions_sha256']) == 64
    assert set(first['code']) == {'__init__.py', 'completion.py'}
    assert set(first['schemas']) == {'example.schema.json'}
    assert first['runtime']['python']


@pytest.mark.parametrize('name', ['rules.py', 'structured_facts.py', 'decision_rules.py',
                                  'nested/new_module.py'])
def test_every_production_module_invalidates_identity(tmp_path, name):
    from ai36_pdf.completion_identity import completion_identity

    inputs, _ = fixture_inputs(tmp_path)
    module = inputs['code_root'] / name
    module.parent.mkdir(parents=True, exist_ok=True)
    module.write_text('VALUE = 1\n')
    before = completion_identity(**inputs)
    module.write_text('VALUE = 2\n')
    after = completion_identity(**inputs)
    assert before != after
    assert before['customer_decisions_sha256'] == after['customer_decisions_sha256']
    assert before['schemas'] == after['schemas']


def test_policy_only_change_invalidates_identity(tmp_path):
    from ai36_pdf.completion_identity import completion_identity

    inputs, policy = fixture_inputs(tmp_path)
    before = completion_identity(**inputs)
    policy.write_text('{"version": 2, "decisions": []}')
    after = completion_identity(**inputs)
    assert before['customer_decisions_sha256'] != after['customer_decisions_sha256']
    assert before['code'] == after['code']
    assert before['schemas'] == after['schemas']


def test_schema_change_invalidates_identity(tmp_path):
    from ai36_pdf.completion_identity import completion_identity

    inputs, _ = fixture_inputs(tmp_path)
    before = completion_identity(**inputs)
    (inputs['schema_root'] / 'example.schema.json').write_text('{"type": "array"}')
    after = completion_identity(**inputs)
    assert before['schemas'] != after['schemas']
    assert before['code'] == after['code']
    assert before['customer_decisions_sha256'] == after['customer_decisions_sha256']


def test_nonproduction_files_are_ignored(tmp_path):
    from ai36_pdf.completion_identity import completion_identity

    inputs, _ = fixture_inputs(tmp_path)
    before = completion_identity(**inputs)
    for name in ['.env', 'cached.pyc', '__pycache__/cached.py',
                 '.worktrees/other/module.py', 'worktrees/other/module.py']:
        path = inputs['code_root'] / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('not production')
    assert before == completion_identity(**inputs)


def test_default_loaders_fingerprint_effective_runtime_payloads(tmp_path, monkeypatch):
    from ai36_pdf.completion_identity import completion_identity
    from ai36_pdf import decision_rules, validation

    inputs, policy = fixture_inputs(tmp_path)
    monkeypatch.setattr(decision_rules, 'load_customer_decisions', inputs['policy_loader'])
    schema = {'type': 'object'}
    monkeypatch.setattr(validation, 'KINDS', ('effective',))
    monkeypatch.setattr(validation, '_load_schema', lambda kind: schema)
    before = completion_identity(code_root=inputs['code_root'])
    policy.write_text('{"version": 3, "decisions": []}')
    changed_policy = completion_identity(code_root=inputs['code_root'])
    assert before['customer_decisions_sha256'] != changed_policy['customer_decisions_sha256']
    assert before['schemas'] == changed_policy['schemas']
    schema['type'] = 'array'
    changed_schema = completion_identity(code_root=inputs['code_root'])
    assert changed_schema['schemas'] != changed_policy['schemas']
    assert set(changed_schema['schemas']) == {'effective.schema.json'}


def test_effective_supplemental_policy_change_invalidates_completion(tmp_path, monkeypatch):
    from ai36_pdf.completion_identity import completion_identity
    from ai36_pdf import decision_rules
    inputs, _ = fixture_inputs(tmp_path)
    payload = {'revision': 1}
    monkeypatch.setattr(decision_rules, 'load_supplemental_policy', lambda name: payload)
    before = completion_identity(**inputs)
    payload['revision'] = 2
    after = completion_identity(**inputs)
    assert before != after
    assert before['code'] == after['code']
    assert before['customer_decisions_sha256'] == after['customer_decisions_sha256']

