import copy


def test_material_release_is_exact_hash_parent_quantity_and_description_bound():
    from ai36_pdf.decision_rules import material_gate_release
    digest = '161c0310679bc018945aa070d5f794c8161ffca4011c341acea76dadcc808594'
    proof = [{'document_sha256': digest, 'page': p, 'config':
              {'rule_id': 'material.explicit_description_and_plan.v1'} if p == 24 else {}}
             for p in (24, 29, 31)]
    facts = [{'fact_id': kind, 'entity_id': 'support:plan:1', 'status': 'present',
              'field_key': 'material.supporting.1.'+kind, 'normalized_value': value,
              'provenance': proof, 'unit': 'шт' if kind == 'quantity' else None}
             for kind, value in [('mark', 'ES1500'), ('quantity', 1)]]
    assert material_gate_release(digest, 'havan.page24-unbound-specification', facts[0], facts)
    assert material_gate_release('a'*64, 'havan.page24-unbound-specification', facts[0], facts) is None
    bad = copy.deepcopy(facts)
    bad[1]['normalized_value'] = 2
    assert material_gate_release(digest, 'havan.page24-unbound-specification', bad[0], bad) is None
    bad = copy.deepcopy(facts)
    bad[0]['normalized_value'] = 'PA25'
    assert material_gate_release(digest, 'havan.page24-unbound-specification', bad[0], bad) is None
    bad = copy.deepcopy(facts)
    for fact in bad:
        fact['provenance'] = [p for p in fact['provenance'] if p['page'] != 31]
    assert material_gate_release(digest, 'havan.page24-unbound-specification', bad[0], bad) is None
