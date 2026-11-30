import pytest

from ai36_pdf.completion import prepare_completion
from ai36_pdf.discovery import records_for_discovery
from ai36_pdf.llm_batch import _digest
from test_semantic_mapping_vl610 import SHEET, inputs


@pytest.mark.parametrize('circuit,has_row', [('', False), ('ВЛ-10кВ ф.03 ПС Чулпаново', False),
                                             ('ВЛ-10кВ ф.01 ПС Чулпаново', True)])
def test_support_facts_survive_independently_of_primary_placement(circuit, has_row):
    doc, metadata, profile, discovery = inputs()
    page = next(p for p in doc['pages'] if p['native_text']['status'] == 'usable')
    blocks = page['native_text']['blocks']
    ref = f'p{page["page"]}:native_text:{len(blocks)}'
    blocks.append({'text': f'Опора №207 {circuit} — стойка СВ110-5', 'bbox_pt': [10, 120, 300, 151]})
    for key, value in [('support.drawing_label', '№207'), ('support.pole_mark', 'СВ110-5')]:
        discovery['items'].append({'entity_type': 'support', 'entity_label': '№207', 'existing': 'unknown',
                                   'field_key': key, 'raw_value': value, 'unit': None, 'evidence_refs': [ref]})
    discovery['covered_evidence_ids'] = [r['evidence_id'] for r in records_for_discovery(doc)]
    discovery['extracted_sha256'] = _digest(doc)
    facts, bindings, review = prepare_completion(doc, metadata, profile, sheet=SHEET, discovery=discovery)
    support = next(e for e in facts['entities'] if e['entity_type'] == 'support' and e['entity_id'].endswith(':207'))
    entity = support['entity_id']
    assert support['parent_entity_id'] == ('line:1' if has_row else None)
    assert (entity in bindings['row_entities'][SHEET].values()) == has_row
    pole = next(f for f in facts['facts'] if f['entity_id'] == entity and f['field_key'] == 'support.pole_mark')
    assert pole['status'] == 'present'
    assert pole['provenance'][0]['config']['evidence_id'] == ref


@pytest.mark.parametrize('feeder,supply,tail,source,expected', [
    ('1', '91', '', 'native_text', 'primary'),
    ('2', '91', '', 'native_text', 'foreign'),
    ('1', '92', '', 'native_text', 'foreign'),
    ('1', '91', '\n2\n1\nКТП-92\n№12', 'native_text', 'unproven'),
    ('1', '91', '', 'ocr', 'unproven'),
])
def test_support_table_requires_one_complete_native_row(feeder, supply, tail, source, expected):
    from ai36_pdf.support_identity import proven_circuit, support_record_marks

    primary = ('0.4', 'вл', 'л', '1', 'ктп', '91')
    record = {'source': source, 'text': ('№п/п\nНомер ВЛИ-0,4кВ\nНомер КТП\nНомер опоры\n'
                                         f'1\n{feeder}\nКТП-{supply}\n№12{tail}')}
    circuit = proven_circuit(support_record_marks(record, '12', primary))
    assert ('unproven' if circuit is None else 'primary' if circuit == primary else 'foreign') == expected
    assert not support_record_marks(record, '120', primary)
