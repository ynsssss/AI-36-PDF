import pytest
from ai36_pdf.source_review_notes import reviewed_notes


def test_review_notes_bound_to_document_and_original_native_locator(monkeypatch):
    doc={'document':{'sha256':'a'*64}}
    r={'evidence_id':'p3:native_text:1','page':3,'source':'native_text','block_index':1}
    monkeypatch.setattr('ai36_pdf.source_review_notes.records_for_discovery',lambda _: [r])
    entry={'text':'Работы, а не расход материала: монтаж 7 м.', 'evidence_refs':[r['evidence_id']]}
    payload={'document_sha256':'a'*64,'notes':[entry,entry]}
    note,=reviewed_notes(doc,payload)
    assert note['parent_entity_id'] is None and note['evidence_refs'][0]['native_block_indices']==[1]
    assert 'монтаж 7 м' in note['text']
    for invalid in ({**payload,'document_sha256':'b'*64}, {**payload,'notes':[{**entry,'evidence_refs':['p3:ocr:1']}]},
                    {**payload,'notes':[{**entry,'cell':'Q5'}]}):
        with pytest.raises(ValueError): reviewed_notes(doc,invalid)
