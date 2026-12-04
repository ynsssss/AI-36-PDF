import copy
import json
from pathlib import Path

from fixture_gate import require


def test_cabinet_quantity_joins_unique_parent_to_work_row_not_adjacent_number():
    require('artifacts/aisks/havan/pipeline.v4/prepared_document.json')
    from ai36_pdf.narrative_equipment import resolved_equipment_quantities, extract_narrative_equipment
    from ai36_pdf.logical_engineering_rows import reconstruct_engineering_rows
    root = Path(__file__).resolve().parents[1]
    for source in ['full_ocr/extracted_document.json', 'pipeline.v4/prepared_document.json']:
        doc = json.loads((root/'artifacts/aisks/havan'/source).read_text())
        narrative = extract_narrative_equipment(doc)
        result = resolved_equipment_quantities(doc, narrative['items'], reconstruct_engineering_rows(doc)['rows'])
        assert result['support:plan:2'][0]['quantity'] == 1
        assert result['support:plan:2'][0]['unit'] == 'шт'
        assert {e['page'] for e in result['support:plan:2'][0]['quantity_rows']} == {28}
        changed = copy.deepcopy(narrative['items'])
        for item in changed:
            item['mark_raw'] = item['mark_raw'].replace('3-4', '3-40')
        assert not resolved_equipment_quantities(doc, changed, reconstruct_engineering_rows(doc)['rows'])


def test_aggregate_cabinet_is_not_allocated_to_two_parents():
    from ai36_pdf.narrative_equipment import resolved_equipment_quantities
    a = {'mark_raw': 'НКУ-ЩУ-3-4 470х300х180', 'parent_reference': 'support:plan:1'}
    b = dict(a, parent_reference='support:plan:2')
    assert not resolved_equipment_quantities({'pages': []}, [a, b], [])


def test_cabinet_with_different_breaker_rating_does_not_borrow_quantity():
    require('artifacts/aisks/havan/pipeline.v4/prepared_document.json')
    from ai36_pdf.narrative_equipment import resolved_equipment_quantities, extract_narrative_equipment
    from ai36_pdf.logical_engineering_rows import reconstruct_engineering_rows
    root=Path(__file__).resolve().parents[1]
    doc=json.loads((root/'artifacts/aisks/havan/pipeline.v4/prepared_document.json').read_text())
    narrative=extract_narrative_equipment(doc)['items']
    rows=reconstruct_engineering_rows(doc)['rows']
    for row in rows:
        if row['page']==28:
            row['description_raw']=row.get('description_raw','').replace('2BA25A','2BA16A')
    assert not resolved_equipment_quantities(doc,narrative,rows)


def test_completion_cabinet_does_not_depend_on_other_parent_materials():
    require('artifacts/aisks/havan/pipeline.v4/prepared_document.json')
    from ai36_pdf.completion import prepare_completion
    from ai36_pdf.metadata import load_project_metadata
    from ai36_pdf.mapping import map_structured_facts
    root = Path(__file__).resolve().parents[1]
    doc = json.loads((root/'artifacts/aisks/havan/pipeline.v4/prepared_document.json').read_text())
    for page in doc['pages']:
        if page['page'] in {29, 31}:
            for block in page['ocr']['blocks']:
                if block['text'].strip() == 'PA 25-1':
                    block['text'] = 'непривязанный материал'
    profile = json.loads((root/'artifacts/templates/canonical_template_profile.v7.json').read_text())
    metadata = load_project_metadata(root/'artifacts/aisks/havan/project_metadata.json', expected_document_sha256=doc['document']['sha256'])
    facts, bindings, _ = prepare_completion(doc, metadata, profile, sheet='ВЛ-0,4кВ')
    mapped = map_structured_facts(facts, profile, bindings=bindings['bindings'], row_entities=bindings['row_entities'])
    cell = next(w for w in mapped['writes'] if w['cell'] == 'AV7')
    items = json.loads(cell['value'])['items']
    cabinet = next(item for item in items if item.get('item_kind') == 'narrative_equipment')
    assert cabinet['quantity'] == 1
    assert cabinet['unit'] == 'шт'
    assert cabinet['status'] == 'resolved'
    assert cabinet['source_pages'] == [13, 28]
