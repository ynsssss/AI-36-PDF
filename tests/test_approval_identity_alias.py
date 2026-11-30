import copy
from ai36_pdf.decision_rules import material_gate_release


def test_legacy_approval_alias_requires_same_document_label_fact():
    digest='161c0310679bc018945aa070d5f794c8161ffca4011c341acea76dadcc808594'
    entity='support:'+digest[:12]+':local:1'
    proof=[{'document_sha256':digest,'page':p,'config':{'rule_id':'material.explicit_description_and_plan.v1'} if p==24 else {}} for p in [24,29,31]]
    facts=[{'fact_id':kind,'entity_id':entity,'status':'present','field_key':'material.supporting.1.'+kind,
            'normalized_value':value,'unit':'шт' if kind=='quantity' else None,'provenance':proof}
           for kind,value in [('mark','ES1500'),('quantity',1)]]
    assert material_gate_release(digest,'havan.page24-unbound-specification',facts[0],facts) is None
    label={'fact_id':'label','entity_id':entity,'status':'present','field_key':'support.drawing_label',
           'normalized_value':'№1','provenance':[{'document_sha256':digest,'page':29}]}
    facts.append(label)
    assert material_gate_release(digest,'havan.page24-unbound-specification',facts[0],facts)
    for bad_label,bad_digest in [('№11',digest),('№1','b'*64)]:
        bad=copy.deepcopy(facts);bad[-1]['normalized_value']=bad_label;bad[-1]['provenance'][0]['document_sha256']=bad_digest
        assert material_gate_release(digest,'havan.page24-unbound-specification',bad[0],bad) is None
