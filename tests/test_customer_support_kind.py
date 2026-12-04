import json
from pathlib import Path

import pytest

from fixture_gate import missing

pytestmark = pytest.mark.skipif(
    missing('artifacts/aisks/havan/pipeline.v4/prepared_document.json'),
    reason='local customer artifact unavailable')


def test_narrative_endpoint_is_not_a_confirmed_structural_type():
    from ai36_pdf.completion import prepare_completion
    from ai36_pdf.metadata import load_project_metadata
    root = Path(__file__).resolve().parents[1]
    doc = json.loads((root/'artifacts/aisks/havan/pipeline.v4/prepared_document.json').read_text())
    profile = json.loads((root/'artifacts/templates/canonical_template_profile.v7.json').read_text())
    metadata = load_project_metadata(root/'artifacts/aisks/havan/project_metadata.json', expected_document_sha256=doc['document']['sha256'])
    facts, _, _ = prepare_completion(doc, metadata, profile, sheet='ВЛ-0,4кВ')
    kind = next(f for f in facts['facts'] if f['field_key'] == 'support.kind' and f['entity_id'] == 'support:plan:2')
    assert kind['status'] == 'conflict'
    assert kind['normalized_value'] is None


def test_endpoint_narrative_does_not_affect_other_support():
    from ai36_pdf.completion import prepare_completion
    from ai36_pdf.metadata import load_project_metadata
    root = Path(__file__).resolve().parents[1]
    doc = json.loads((root/'artifacts/aisks/havan/pipeline.v4/prepared_document.json').read_text())
    profile = json.loads((root/'artifacts/templates/canonical_template_profile.v7.json').read_text())
    metadata = load_project_metadata(root/'artifacts/aisks/havan/project_metadata.json', expected_document_sha256=doc['document']['sha256'])
    facts, _, _ = prepare_completion(doc, metadata, profile, sheet='ВЛ-0,4кВ')
    kind = next(f for f in facts['facts'] if f['field_key'] == 'support.kind' and f['entity_id'] == 'support:plan:1')
    assert kind['status'] == 'present'
    assert kind['normalized_value'] == 'Промежуточная'
