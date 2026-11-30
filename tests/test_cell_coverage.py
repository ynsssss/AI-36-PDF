import json
from pathlib import Path
import pytest


def test_real_cell_coverage_distinguishes_policy_conflict_and_unparsed_fields():
    from ai36_pdf.cell_coverage import explain_cell_coverage
    root=Path(__file__).resolve().parents[1]
    directory=root/'artifacts/aisks/havan/pipeline.v1'
    if not directory.exists():
        pytest.skip('local Havan fixture unavailable')
    facts=json.loads((directory/'filled.facts.json').read_text())
    bindings=json.loads((directory/'filled.bindings.json').read_text())
    review=json.loads((directory/'filled.review.json').read_text())
    profile=json.loads((root/'artifacts/templates/canonical_template_profile.v7.json').read_text())
    trace=json.loads((directory/'filled.mapping_trace.json').read_text())
    rows=explain_cell_coverage(facts,bindings,review,profile,
        {'writes':trace['entries'],'review_issues':[]})
    lookup={r['cell']:r for r in rows}
    assert lookup['C4']['status']=='source_conflict'
    assert lookup['L4']['status']=='source_conflict'
    assert lookup['R6']['status']=='policy_unconfirmed'
    assert lookup['Y6']['status']=='policy_unconfirmed'
    assert lookup['O6']['status']=='policy_unconfirmed'
    assert lookup['AH6']['status']=='category_unresolved'
    assert lookup['B4']['status']=='written'
    assert lookup['C6']['status']=='not_applicable'
    assert lookup['F6']['status']=='not_applicable'
    assert lookup['B6']['status']=='not_applicable'
    assert all(r['reason'] for r in rows if r['status']!='written')
