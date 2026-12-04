import copy
import json
from pathlib import Path

import pytest

from fixture_gate import missing

pytestmark = pytest.mark.skipif(
    missing('artifacts/aisks/havan/pipeline.v4/prepared_document.json'),
    reason='local customer artifact unavailable')


def test_visual_ice_correction_keeps_raw_evidence_and_is_hash_region_bound():
    from ai36_pdf.visual_corrections import corrected_reading
    root = Path(__file__).resolve().parents[1]
    doc = json.loads((root/'artifacts/aisks/havan/pipeline.v4/prepared_document.json').read_text())
    page = next(p for p in doc['pages'] if p['page'] == 10)
    block = next(b for b in page['ocr']['blocks'] if b['text'] == 'Район по толщине стенки льда – I.')
    before = copy.deepcopy(block)
    correction = corrected_reading(doc['document']['sha256'], page, block, 'project.ice_district')
    assert correction['normalized_value'] == '2'
    assert correction['raw_text'] == block['text']
    assert block == before
    assert corrected_reading('a'*64, page, block, 'project.ice_district') is None
    shifted = dict(block, bbox_px=[0, 0, 10, 10])
    assert corrected_reading(doc['document']['sha256'], page, shifted, 'project.ice_district') is None


def test_havan_completion_resolves_corrected_ice_through_normal_mapper():
    from ai36_pdf.completion import prepare_completion
    from ai36_pdf.mapping import map_structured_facts
    root = Path(__file__).resolve().parents[1]
    def read(path):
        return json.loads((root/path).read_text())
    doc = read('artifacts/aisks/havan/pipeline.v4/prepared_document.json')
    profile = read('artifacts/templates/canonical_template_profile.v7.json')
    from ai36_pdf.metadata import load_project_metadata
    metadata = load_project_metadata(root/'artifacts/aisks/havan/project_metadata.json', expected_document_sha256=doc['document']['sha256'])
    facts, bindings, _ = prepare_completion(doc, metadata, profile, sheet='ВЛ-0,4кВ')
    mapped = map_structured_facts(facts, profile, bindings=bindings['bindings'], row_entities=bindings['row_entities'])
    writes = {w['cell']:w['value'] for w in mapped['writes']}
    assert writes['L4'] == '2'
    assert all(writes[f'AT{row}'] == '2' for row in range(4, 9))
    fact = next(f for f in facts['facts'] if f['field_key'] == 'project.ice_district')
    assert any(p['config'].get('visual_correction') for p in fact['provenance'])
