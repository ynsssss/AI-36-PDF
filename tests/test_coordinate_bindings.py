import json
from pathlib import Path

import pytest

from fixture_gate import missing

pytestmark = pytest.mark.skipif(
    missing('artifacts/aisks/havan/pipeline.v4/prepared_document.json'),
    reason='local customer artifact unavailable')


def test_geometry_planner_binds_only_complete_explicit_xy_metadata(tmp_path):
    from ai36_pdf.completion import prepare_completion
    from ai36_pdf.metadata import load_project_metadata
    from ai36_pdf.mapping import map_structured_facts
    from ai36_pdf.coordinate_bindings import add_coordinate_bindings
    root=Path(__file__).resolve().parents[1]
    doc=json.loads((root/'artifacts/aisks/havan/pipeline.v4/prepared_document.json').read_text())
    profile=json.loads((root/'artifacts/templates/canonical_template_profile.v7.json').read_text())
    raw=json.loads((root/'artifacts/aisks/havan/project_metadata.json').read_text())
    raw['coordinates']={'crs':'МСК-16','axis_order':'XY','zone':'explicit-test-zone'}
    path=tmp_path/'metadata.json'; path.write_text(json.dumps(raw))
    metadata=load_project_metadata(path,expected_document_sha256=doc['document']['sha256'])
    facts, bindings, review=prepare_completion(doc,metadata,profile,sheet='ВЛ-0,4кВ')
    add_coordinate_bindings(doc,facts,bindings,review,profile,metadata)
    mapped=map_structured_facts(facts,profile,bindings=bindings['bindings'],row_entities=bindings['row_entities'])
    writes={w['cell']:w['value'] for w in mapped['writes']}
    assert writes['R6']=='1294806.33' and writes['S6']=='466284.92'
    assert writes['R7']=='1294824.97' and writes['S7']=='466284.26'
    assert 'R5' not in writes and 'S5' not in writes
    for axes in ('YX', None):
        metadata['coordinates']['axis_order']=axes
        other, b, r=prepare_completion(doc,metadata,profile,sheet='ВЛ-0,4кВ')
        add_coordinate_bindings(doc,other,b,r,profile,metadata)
        assert not any(f['field_key'].startswith('geometry.') and f['entity_id'].startswith('support:')
                       and f['status']=='present' for f in other['facts'])
