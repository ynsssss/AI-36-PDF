def test_customer_support_family_selection_is_project_scoped_and_retains_alternatives():
    from ai36_pdf.decision_rules import select_support_family
    digest='161c0310679bc018945aa070d5f794c8161ffca4011c341acea76dadcc808594'
    poles=[('СВ 95-3,5',), ('СВ 110-5',)]
    selected, rejected, action=select_support_family(digest, poles)
    assert selected == poles[:1]
    assert rejected == poles[1:]
    assert action['rule_id'] == 'havan.support-type-sv95'
    assert select_support_family('b'*64, poles) == (poles, [], None)
