import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ai36_pdf.cli import build_parser, main


class PipelineTests(unittest.TestCase):
    def test_run_pdf_only_parser_defaults_and_opt_in(self):
        common = ['run', '--extracted', 'source.json', '--metadata', 'metadata.json',
                  '--profile', 'profile.json', '--template', 'blank.xlsx',
                  '--sheet', 'ВЛ-0,4кВ', '--output', 'run-dir', '--without-llm']
        self.assertFalse(build_parser().parse_args(common).pdf_only)
        self.assertTrue(build_parser().parse_args(common + ['--pdf-only']).pdf_only)

    def test_run_forwards_source_boundary_and_resume_binds_it(self):
        from ai36_pdf.pipeline import run_pipeline, PipelineError
        from ai36_pdf.cli import _complete
        root = Path(__file__).resolve().parents[1]
        source = root/'artifacts/aisks/havan/full_ocr/extracted_document.json'
        if not source.is_file():
            self.skipTest(f'local fixture unavailable: {source}')
        with tempfile.TemporaryDirectory() as temp:
            args = build_parser().parse_args([
                'run', '--extracted', str(source), '--metadata',
                str(root/'artifacts/aisks/havan/project_metadata.json'),
                '--profile', str(root/'artifacts/templates/canonical_template_profile.v7.json'),
                '--template', str(root/'artifacts/templates/canonical_blank.v7.xlsx'),
                '--sheet', 'ВЛ-0,4кВ', '--output', str(Path(temp)/'run'),
                '--without-llm', '--no-numeric-check'])
            # Exercise the orchestrator independently of parser support.
            args.pdf_only = True
            with patch('ai36_pdf.cli._complete', wraps=_complete) as complete, contextlib.redirect_stdout(io.StringIO()):
                run_pipeline(args)
            self.assertIs(complete.call_args.args[0].pdf_only, True)
            review = json.loads((Path(args.output)/'filled.review.json').read_text())
            self.assertEqual(review['source_boundary']['mode'], 'pdf_only')
            trace = json.loads((Path(args.output)/'filled.mapping_trace.json').read_text())
            self.assertFalse({'project.object_code', 'commissioning.date'} &
                             {entry['field_key'] for entry in trace['entries']})
            args.resume = True
            args.pdf_only = False
            with patch('ai36_pdf.cli._complete') as complete:
                with self.assertRaises(PipelineError):
                    run_pipeline(args)
                complete.assert_not_called()

    def test_all_extra_contains_pipeline_optional_dependencies(self):
        import tomllib
        root=Path(__file__).resolve().parents[1]
        extras=tomllib.loads((root/'pyproject.toml').read_text())['project']['optional-dependencies']
        required=set().union(*(set(extras[name]) for name in ('pdf','excel','ocr','ocr-refine','llm','aisks')))
        self.assertTrue(required.issubset(set(extras['all'])))

    def test_local_pdf_can_reuse_only_matching_complete_ocr_cache(self):
        from ai36_pdf.pipeline import run_pipeline
        root=Path(__file__).resolve().parents[1]
        cache=root/'artifacts/aisks/havan/full_ocr/extracted_document.json'
        if not cache.exists():
            self.skipTest('local Havan fixture unavailable')
        pdf=json.loads(cache.read_text())['document']['path']
        with tempfile.TemporaryDirectory() as temp:
            args=build_parser().parse_args(['run','--pdf',pdf,'--ocr-cache',str(cache),
                '--metadata',str(root/'artifacts/aisks/havan/project_metadata.json'),
                '--profile',str(root/'artifacts/templates/canonical_template_profile.v7.json'),
                '--template',str(root/'artifacts/templates/canonical_blank.v7.xlsx'),
                '--sheet','ВЛ-0,4кВ','--output',str(Path(temp)/'run'),
                '--without-llm','--no-numeric-check'])
            with patch('ai36_pdf.cli._extract',side_effect=AssertionError('OCR must be reused')), contextlib.redirect_stdout(io.StringIO()):
                report=run_pipeline(args)
            self.assertTrue(report['ocr_reused'])
            self.assertEqual(report['readable_pages'],33)

    def test_cli_resume_reaches_pipeline_owned_checkpoint_checks(self):
        with tempfile.TemporaryDirectory() as temp:
            args=['run','--extracted','source.json','--metadata','metadata.json',
                '--profile','profile.json','--template','blank.xlsx','--sheet','ВЛ-0,4кВ',
                '--output',temp,'--resume','--without-llm']
            with patch('ai36_pdf.pipeline.run_pipeline',return_value={'resumed':True}) as runner, contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(main(args),0)
                runner.assert_called_once()

    def test_run_command_has_explicit_external_data_gate(self):
        parser=build_parser()
        common=['run','--extracted','source.json','--metadata','metadata.json',
            '--profile','profile.json','--template','blank.xlsx','--sheet','ВЛ-0,4кВ',
            '--output','run-dir']
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                parser.parse_args(common)
        args=parser.parse_args(common+['--allow-external-llm'])
        self.assertTrue(args.allow_external_llm)
        self.assertTrue(args.verify_numeric)
        self.assertEqual(args.extracted,'source.json')

    def test_offline_run_produces_verified_workbook_and_refuses_changed_inputs_on_resume(self):
        from ai36_pdf.pipeline import PipelineError, run_pipeline
        root=Path(__file__).resolve().parents[1]
        source=root/'artifacts/aisks/havan/full_ocr/extracted_document.json'
        if not source.exists():
            self.skipTest('local Havan fixture unavailable')
        with tempfile.TemporaryDirectory() as temp:
            output=Path(temp)/'run'
            args=build_parser().parse_args(['run','--extracted',str(source),
                '--metadata',str(root/'artifacts/aisks/havan/project_metadata.json'),
                '--profile',str(root/'artifacts/templates/canonical_template_profile.v7.json'),
                '--template',str(root/'artifacts/templates/canonical_blank.v7.xlsx'),
                '--sheet','ВЛ-0,4кВ','--output',str(output),'--without-llm'])
            with contextlib.redirect_stdout(io.StringIO()):
                report=run_pipeline(args)
            self.assertEqual(report['llm_status'],'disabled_explicitly')
            self.assertEqual(report['readable_pages'],33)
            self.assertTrue((output/'filled.xlsx').is_file())
            self.assertEqual(report['template_integrity'],'passed')
            args.resume=True
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(run_pipeline(args),report)
            (output/'filled.xlsx').write_bytes(b'tampered')
            with self.assertRaises(PipelineError):
                run_pipeline(args)

    def test_resume_refuses_changed_effective_policy_without_touching_outputs(self):
        from ai36_pdf.pipeline import PipelineError, run_pipeline
        from ai36_pdf.decision_rules import load_customer_decisions
        root=Path(__file__).resolve().parents[1]
        source=root/'artifacts/aisks/havan/full_ocr/extracted_document.json'
        if not source.exists():
            self.skipTest('local Havan fixture unavailable')
        policy=load_customer_decisions()
        with tempfile.TemporaryDirectory() as temp:
            registry=Path(temp)/'policy'
            registry.mkdir()
            policy_path=registry/'customer_decisions.v1.json'
            policy_path.write_text(json.dumps(policy))
            # The effective registry now also contains explicit execution approvals
            # and exact-example correspondences; isolate the whole policy fixture.
            for name in ('execution_approvals.v1.json', 'visual_corrections.v1.json', 'example_materials.v1.json', 'coordinate_bindings.v1.json'):
                (registry/name).write_bytes((root/'artifacts/rules'/name).read_bytes())
            output=Path(temp)/'run'
            args=build_parser().parse_args(['run','--extracted',str(source),
                '--metadata',str(root/'artifacts/aisks/havan/project_metadata.json'),
                '--profile',str(root/'artifacts/templates/canonical_template_profile.v7.json'),
                '--template',str(root/'artifacts/templates/canonical_blank.v7.xlsx'),
                '--sheet','ВЛ-0,4кВ','--output',str(output),'--without-llm','--no-numeric-check'])
            with patch('ai36_pdf.decision_rules.files',return_value=registry), contextlib.redirect_stdout(io.StringIO()):
                run_pipeline(args)
                before={str(p.relative_to(output)):p.read_bytes() for p in output.rglob('*') if p.is_file()}
                policy['decisions'][0]['rules'][0]['outcome']='open'
                policy_path.write_text(json.dumps(policy))
                args.resume=True
                with patch('ai36_pdf.cli._complete') as completion, patch('ai36_pdf.cli._extract') as extraction:
                    with self.assertRaisesRegex(PipelineError,'stage preflight failed'):
                        run_pipeline(args)
                    completion.assert_not_called()
                    extraction.assert_not_called()
                after={str(p.relative_to(output)):p.read_bytes() for p in output.rglob('*') if p.is_file()}
                self.assertEqual(before,after)

    def test_llm_client_is_called_and_suggestions_reach_review_without_bypassing_mapper(self):
        from ai36_pdf.pipeline import run_pipeline
        from ai36_pdf.openrouter import OpenRouterConfig
        from openpyxl import load_workbook
        root=Path(__file__).resolve().parents[1]
        source=root/'artifacts/aisks/havan/full_ocr/extracted_document.json'
        if not source.exists():
            self.skipTest('local Havan fixture unavailable')
        class FakeClient:
            calls=0
            def complete_json(self,messages):
                self.calls+=1
                data=json.loads(next(m['content'] for m in messages if m['role']=='user'))
                if 'context' in data:
                    return {'items':[], 'questions':[]}
                return {'suggestions':[{'kind':'unsupported','field_key':'geometry.source_x',
                    'raw_value':'123','unit':None,'uncertainty':'low','rationale':'not authoritative',
                    'evidence_refs':[data['allowed_evidence_ids'][0]]}],'unresolved_questions':[]}
        fake=FakeClient()
        with tempfile.TemporaryDirectory() as temp:
            output=Path(temp)/'run'
            args=build_parser().parse_args(['run','--extracted',str(source),
                '--metadata',str(root/'artifacts/aisks/havan/project_metadata.json'),
                '--profile',str(root/'artifacts/templates/canonical_template_profile.v7.json'),
                '--template',str(root/'artifacts/templates/canonical_blank.v7.xlsx'),
                '--sheet','ВЛ-0,4кВ','--output',str(output),'--allow-external-llm',
                '--env-file',str(Path(temp)/'absent.env')])
            config=OpenRouterConfig('test-key','test-model','https://openrouter.ai/api/v1',30)
            with patch('ai36_pdf.openrouter.OpenRouterConfig.from_env',return_value=config), contextlib.redirect_stdout(io.StringIO()):
                report=run_pipeline(args,client=fake)
                calls=fake.calls
                args.resume=True
                self.assertEqual(run_pipeline(args,client=fake),report)
                self.assertEqual(fake.calls,calls)
            self.assertGreater(calls,0)
            self.assertEqual(report['llm_status'],'completed')
            self.assertEqual(report['engineering_status'],'completed')
            self.assertTrue((output/'engineering_semantics.json').is_file())
            self.assertEqual(report['provider_mode'],'injected')
            review=json.loads((output/'filled.review.json').read_text())
            self.assertGreater(len(review['llm_application']['rejected']),0)
            self.assertIn('LLM-разбор',load_workbook(output/'filled.review.xlsx').sheetnames)
            self.assertTrue(all(not e['field_key'].startswith('geometry.')
                for e in json.loads((output/'filled.mapping_trace.json').read_text())['entries']))


if __name__=='__main__':
    unittest.main()
