import pytest
from ai36_pdf.llm_batch import _digest
from ai36_pdf.semantic_mapping import apply_semantic_mapping
from test_delivery_review_equipment import _build


@pytest.mark.parametrize('reverse', [False, True])
def test_foreign_quantity_never_reaches_first_cabinet(reverse):
    doc, facts, bindings, review, profile, artifact = _build(
        [('ВЩУ-1','№1'),('ВЩУ-2','№44')], supports=('№1','№44'), support_rows=(9,))
    del review['support_parent_proofs']['support:2']
    text = doc['pages'][0]['native_text']['blocks'][-1]
    text['text'] += ' Количество: 7 шт.'
    artifact['extracted_sha256'] = _digest(doc)
    artifact['items'][1].update(field_key='equipment.quantity', raw_value='7',
                                normalized_value='7', unit='шт', normalization='numeric')
    if reverse: artifact['items'].reverse()
    out, plan, report = apply_semantic_mapping(doc, facts, bindings, review, profile, artifact)
    assert [(e['parent_entity_id']) for e in out['entities'] if e['entity_type']=='equipment'] == ['support:1']
    assert not any(f['field_key']=='equipment.quantity' for f in out['facts'])
    assert any(f['field_key']=='equipment.mark' and f['normalized_value']=='ВЩУ-1' for f in out['facts'])
    assert any(r['item']['raw_value']=='7' and r['reason']=='equipment_parent_support_unproven'
               for r in report['semantic_mapping']['rejected_items'])
