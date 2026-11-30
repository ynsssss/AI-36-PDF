import copy
import unittest

from ai36_pdf.contracts import build_extracted_document
from ai36_pdf.llm_suggestions import validate_suggestions


class LLMEnrichmentTests(unittest.TestCase):
    def test_only_quoted_permitted_project_field_can_become_a_candidate(self):
        from ai36_pdf.llm_enrichment import candidate_groups_from_suggestions
        doc = build_extracted_document(path='source.pdf', sha256='a'*64, page_count=1,
            pages=[{'page':1,'native_text':{'status':'usable','engine':'PyMuPDF',
                'blocks':[{'text':'Подразделение: Буинский РЭС'}]}}])
        def suggestion(field, raw):
            return {'kind':'project:1','field_key':field,'raw_value':raw,'unit':None,
                'rationale':'Дословное значение','uncertainty':'low','evidence_refs':['p1:native_text:0']}
        artifact = validate_suggestions({'suggestions':[
            suggestion('project.department','Буинский РЭС'),
            suggestion('geometry.source_x','Буинский РЭС'),
            suggestion('project.full_title','Выдуманное название')],
            'unresolved_questions':[]},['p1:native_text:0'],'a'*64,'test-model')
        before=copy.deepcopy(doc)
        groups, report = candidate_groups_from_suggestions(doc,artifact,project_entity_id='project:1')
        self.assertEqual(doc,before)
        self.assertEqual(len(groups),1)
        self.assertEqual(groups[0].candidates[0].normalized_value,'Буинский РЭС')
        self.assertEqual(groups[0].candidates[0].provenance[0].engine,'PyMuPDF')
        self.assertEqual(groups[0].candidates[0].provenance[0].config['llm_model'],'test-model')
        self.assertEqual(len(report['rejected']),2)

    def test_completion_keeps_existing_fact_when_model_quotes_another_value(self):
        import json
        from pathlib import Path
        from ai36_pdf.completion import prepare_completion
        from ai36_pdf.llm_suggestions import build_evidence_records
        root=Path(__file__).resolve().parents[1]
        source=root/'artifacts/aisks/havan/full_ocr/extracted_document.json'
        if not source.exists():
            self.skipTest('local Havan fixture unavailable')
        doc=json.loads(source.read_text())
        from ai36_pdf.metadata import load_project_metadata
        metadata=load_project_metadata(root/'artifacts/aisks/havan/project_metadata.json',
                                       expected_document_sha256=doc['document']['sha256'])
        profile=json.loads((root/'artifacts/templates/canonical_template_profile.v7.json').read_text())
        original,_,_=prepare_completion(doc,metadata,profile,sheet='ВЛ-0,4кВ')
        record=next(r for r in build_evidence_records(doc) if r['source']=='native_text')
        artifact=validate_suggestions({'suggestions':[{'kind':'field','field_key':'project.department',
            'raw_value':record['text'][:20],'unit':None,'uncertainty':'low','rationale':'quote',
            'evidence_refs':[record['evidence_id']]}],'unresolved_questions':[]},
            [record['evidence_id']],doc['document']['sha256'],'test-model')
        changed,_,review=prepare_completion(doc,metadata,profile,sheet='ВЛ-0,4кВ',llm_suggestions=artifact)
        old=next(f for f in original['facts'] if f['field_key']=='project.department')
        new=next(f for f in changed['facts'] if f['field_key']=='project.department')
        self.assertEqual(new,old)
        self.assertEqual(review['llm_application']['preserved_existing'],['project.department'])


if __name__=='__main__':
    unittest.main()
