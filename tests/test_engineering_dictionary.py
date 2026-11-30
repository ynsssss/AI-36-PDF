import json
from ai36_pdf.llm_suggestions import suggestions_messages


def test_review_prompt_defines_electrical_supply_and_department():
    messages=suggestions_messages([{'evidence_id':'p1:ocr:0','page':1,'source':'ocr','block_index':0,'text':'source'}])
    prompt=' '.join(m['content'] for m in messages if m['role']=='system')
    assert 'электрическая цепочка питания' in prompt
    assert 'не поставщики' in prompt
    assert 'подразделение электросетевой организации' in prompt
    assert 'не проектировщик' in prompt
    assert 'project.supply_chain' in prompt


def test_dictionary_is_data_and_keeps_critical_exclusions():
    from ai36_pdf.engineering_dictionary import FIELD_DICTIONARY
    dictionary=json.dumps(FIELD_DICTIONARY,ensure_ascii=False)
    assert 'геометр' in dictionary.lower()
    assert 'агрегат' in dictionary.lower()
    assert 'support.operational_id' in dictionary
    assert 'project.supply_chain' in FIELD_DICTIONARY
