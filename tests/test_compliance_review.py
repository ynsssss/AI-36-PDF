from ai36_pdf import compliance_review
from fixture_gate import require


def test_written_nested_unresolved_is_developer_issue_not_closed_or_customer_question():
    review = {'sheet': 'S', 'questions': [{'question': 'stale'}], 'cell_coverage': [
        {'cell': 'AV7', 'status': 'written', 'resolution_status': 'partial',
         'reason': 'quantity unknown', 'entity_id': 'support:2', 'fact_id': 'f'}]}
    compliance_review.finalize_review({'facts': []}, review, {'writes': [], 'review_issues': []})
    assert review['questions'] == []
    assert review['review_items'][0]['owner'] == 'developer'
    assert review['review_items'][0]['type'] == 'technical_gap'
    assert review['status'] == 'technical_review_required'
    assert review['question_history'] == [{'question': 'stale'}]


def test_date_question_does_not_reask_already_chosen_source():
    review = {'sheet': 'S', 'questions': [], 'cell_coverage': [
        {'cell': 'Y6', 'status': 'policy_unconfirmed', 'reason': 'format pending',
         'header': 'Дата ввода в эксплуатацию', 'entity_id': 'support:2', 'fact_id': None}]}
    compliance_review.finalize_review({'facts': []}, review, {'writes': [], 'review_issues': []})
    item = review['questions'][0]
    assert item['owner'] == 'engineer'
    assert item['type'] == 'business_decision'
    assert item['targets'] == [{'sheet': 'S', 'cell': 'Y6'}]
    assert 'oo.plan_comissioning_date' in item['question']
    assert 'Откуда' not in item['question']


def test_saved_confirmed_rule_is_not_execution_evidence():
    facts = {'facts': [], 'applied_customer_decisions': [{
        'decision_id': 'd', 'scope': {'applies_to': 'all_projects'},
        'rules': [{'rule_id': 'r', 'outcome': 'confirmed', 'statement': 'saved text'}]}]}
    review = {'sheet': 'S', 'questions': [], 'cell_coverage': []}
    compliance_review.finalize_review(facts, review, {'writes': [], 'review_issues': []})
    outcome = review['customer_decision_outcomes'][0]
    assert outcome['status'] == 'blocked'
    assert outcome['reason_code'] == 'implementation_not_evidenced'
    assert outcome['written_targets'] == []


def test_complete_written_cells_do_not_generate_questions():
    review = {'sheet': 'S', 'questions': [], 'cell_coverage': [
        {'cell': 'L4', 'status': 'written', 'resolution_status': 'complete'}]}
    compliance_review.finalize_review({'facts': []}, review, {'writes': [], 'review_issues': []})
    assert review['questions'] == []
    assert review['review_items'] == []
    assert review['status'] == 'complete'


def test_public_complete_finalizes_current_review(tmp_path):
    require('artifacts/aisks/havan/full_ocr/extracted_document.json')
    import contextlib
    import io
    import json
    from pathlib import Path
    from ai36_pdf.cli import main
    root = Path(__file__).resolve().parents[1]
    output = tmp_path / 'current.xlsx'
    with contextlib.redirect_stdout(io.StringIO()):
        assert main(['complete', str(root/'artifacts/aisks/havan/full_ocr/extracted_document.json'),
                     '--metadata', str(root/'artifacts/aisks/havan/project_metadata.json'),
                     '--template', str(root/'artifacts/templates/canonical_blank.v7.xlsx'),
                     '--profile', str(root/'artifacts/templates/canonical_template_profile.v7.json'),
                     '--sheet', 'ВЛ-0,4кВ', '--output', str(output)]) == 0
    review = json.loads(output.with_suffix('.review.json').read_text())
    assert 'customer_decision_outcomes' in review
    assert review['engineering_dispositions']
    assert len(review['engineering_dispositions']) == len(review['engineering_items'])
    assert all(entry['source_item_id'] and entry['evidence_refs'] for entry in review['engineering_dispositions'])
    assert all(q['owner'] != 'developer' for q in review['questions'])
    assert any(item['owner'] == 'developer' for item in review['review_items'])
    assert not any('Уточнить район гололёда' in q['question'] for q in review['questions'])
    assert any(q['type']=='source_conflict' and q['cells']=='C4' and q['fact_ids'] and q['evidence_refs'] for q in review['questions'])
    assert any(q['type']=='source_conflict' and q['cells']=='V7' for q in review['questions'])
    assert not any(q['cells']=='J4' for q in review['questions'])
    assert len(review['questions']) < 15
    assert not any(q['reason_code']=='category_unresolved' for q in review['questions'])
    outcomes=review['customer_decision_outcomes']
    assert {'customer-answer-1','customer-answer-2'} <= {o['decision_id'] for o in outcomes}
    assert not any(o['reason_code']=='implementation_not_evidenced' for o in outcomes)


def test_repeated_date_targets_form_one_question():
    review = {'sheet':'S', 'questions':[], 'cell_coverage':[
        {'cell':f'Y{r}', 'header':'Дата ввода', 'status':'policy_unconfirmed',
         'entity_id':f'support:{r}', 'reason':'same blocker'} for r in (6,7)]}
    compliance_review.finalize_review({'facts':[]}, review, {'writes':[], 'review_issues':[]})
    assert len(review['questions']) == 1
    assert {target['cell'] for target in review['questions'][0]['targets']} == {'Y6','Y7'}


def test_executed_family_action_is_not_conflated_with_physical_write():
    facts={'document':{'sha256':'a'*64}, 'facts':[], 'applied_customer_decisions':[
        {'decision_id':'d','scope':{'document_sha256':'a'*64},'rules':[{'rule_id':'r','outcome':'limited'}]}]}
    review={'sheet':'S','questions':[],'cell_coverage':[], 'rule_actions':[
        {'decision_id':'d','rule_id':'r','document_sha256':'a'*64,'status':'applied',
         'action':'select_family','fact_ids':[],'reason_code':'selection_executed'}]}
    compliance_review.finalize_review(facts,review,{'writes':[],'review_issues':[]})
    result=review['customer_decision_outcomes'][0]
    assert result['status']=='applied'
    assert result['written_targets']==[]


def test_uncreated_identity_and_untriaged_discovery_question_remain_active():
    original={'cells':'строка не создана','question':'identity_not_corroborated_or_conflicting_role: №2','sources':[]}
    review={'sheet':'S','questions':[original],'cell_coverage':[]}
    compliance_review.finalize_review({'facts':[]},review,{'writes':[],'review_issues':[]})
    assert review['status']=='technical_review_required'
    assert any(item['question']==original['question'] and item['status']=='open' for item in review['review_items'])
    assert review['question_history']==[original]
    # Running finalization twice must neither hide nor duplicate the item.
    compliance_review.finalize_review({'facts':[]},review,{'writes':[],'review_issues':[]})
    assert len(review['review_items'])==1


def test_known_deferred_date_rule_has_precise_blocker_not_missing_implementation():
    facts={'document':{'sha256':'a'*64},'facts':[], 'applied_customer_decisions':[
        {'decision_id':'customer-answer-4','scope':{'applies_to':'all_projects'},'rules':[
            {'rule_id':'commissioning-date.literal-field-pending-confirmation','outcome':'open'}]}]}
    review={'sheet':'S','questions':[],'cell_coverage':[]}
    compliance_review.finalize_review(facts,review,{'writes':[],'review_issues':[]})
    assert review['customer_decision_outcomes'][0]['reason_code']=='date_field_semantics_and_target_approval_required'


def test_scoped_release_stays_visible_when_other_scope_items_are_blocked():
    digest='161c0310679bc018945aa070d5f794c8161ffca4011c341acea76dadcc808594'
    rule='havan.page24-unbound-specification'
    proof=[{'document_sha256':digest,'page':page,'config':
            {'rule_id':'material.explicit_description_and_plan.v1'} if page==24 else {}}
           for page in (24,29,31)]
    facts={'document':{'sha256':digest}, 'facts':[
        {'fact_id':kind,'entity_id':'support:plan:1','status':'present',
         'field_key':'material.supporting.1.'+kind,'normalized_value':value,
         'unit':'шт' if kind=='quantity' else None,'provenance':proof}
        for kind,value in [('mark','ES1500'),('quantity',1)]],
        'applied_customer_decisions':[{'decision_id':'d','scope':{'document_sha256':digest},
            'rules':[{'rule_id':rule,'outcome':'open'}]}]}
    review={'sheet':'S','questions':[],'cell_coverage':[]}
    blocked={'decision_id':'d','rule_id':rule,'affected_paths':['/facts/another-item']}
    mapped={'writes':[{'fact_id':kind,'sheet':'S','cell':cell} for kind,cell in
                      [('mark','AH6'),('quantity','AI6')]],'review_issues':[blocked]}
    compliance_review.finalize_review(facts,review,mapped)
    outcome=review['customer_decision_outcomes'][0]
    assert outcome['status']=='partial'
    assert outcome['written_targets']==[{'sheet':'S','cell':'AH6'},{'sheet':'S','cell':'AI6'}]
    assert blocked in outcome['evidence_refs']
    assert outcome['release_condition']

