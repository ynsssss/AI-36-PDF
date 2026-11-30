"""One explicit, resumable source → OCR → LLM → confirmed Excel command."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from .aisks_ingest import IngestRun, file_hash
from .metadata import load_project_metadata
from .validation import require_valid


class PipelineError(RuntimeError):
    """Redacted pipeline error; never embeds provider/DB response bodies."""


def _read(path):
    return json.loads(Path(path).read_text('utf-8'))


def _write(path, value):
    with Path(path).open('x', encoding='utf-8') as stream:
        json.dump(value, stream, ensure_ascii=False, allow_nan=False, indent=2)


class PipelineRun(IngestRun):
    def __init__(self, output, context):
        super().__init__(output, context)
        self.path = self.output / 'pipeline_manifest.json'
        self.lock = self.output / '.pipeline.lock'

    def _target(self, name):
        if name in {'pipeline_manifest.json', '.pipeline.lock'}:
            raise PipelineError('Reserved pipeline artifact name')
        return super()._target(name)


def _coverage(document):
    require_valid('extracted_document', document)
    expected = set(range(1, document['document']['page_count']+1))
    actual = {p['page'] for p in document['pages']
        if (p.get('native_text',{}).get('status') == 'usable'
            and (p['native_text'].get('text','').strip() or p['native_text'].get('blocks')))
        or (p.get('ocr',{}).get('status') == 'success' and p['ocr'].get('blocks'))}
    if expected != actual:
        raise PipelineError('Full readable page coverage is required before LLM/export')
    return len(actual)


def _check_outputs(directory, completion):
    for name, digest in completion['outputs'].items():
        if Path(name).name != name:
            raise PipelineError('Invalid completion artifact path')
        path = directory / name
        if path.is_symlink() or not path.is_file() or file_hash(path) != digest:
            raise PipelineError('Completion artifact changed; refusing resume')


def run_pipeline(args, *, client=None):
    """A supplied client is an offline contract seam, never reported as live."""
    from .cli import _aisks_ingest, _extract, _complete
    from .openrouter import OpenRouterClient, OpenRouterConfig, load_local_env
    from .completion_identity import completion_identity

    stage = 'preflight'
    try:
        replay = bool(getattr(args, 'replay_llm', False))
        if sum(map(bool, (args.allow_external_llm, args.without_llm, replay))) != 1:
            raise PipelineError('Select exactly one explicit LLM mode')
        if replay and not (args.discovery and args.semantic_mapping):
            raise PipelineError('--replay-llm requires --discovery and --semantic-mapping')
        if not replay and any(getattr(args, k, None) for k in ('semantic_mapping','engineering_semantics','llm_suggestions')):
            raise PipelineError('Saved mapping/engineering/suggestions require --replay-llm')
        if args.insecure and not args.object_code:
            raise PipelineError('--insecure applies only to AIS HTTPS ingestion')
        # Validate all local paths/config before creating output or transmitting.
        profile = _read(args.profile)
        require_valid('template_profile', profile)
        if args.sheet not in profile['sheets']:
            raise PipelineError('Sheet is not registered in the template profile')
        template = Path(args.template).expanduser().resolve()
        if file_hash(template) != profile['blank_template_sha256']:
            raise PipelineError('Template SHA does not match the registered profile')
        source = Path(args.extracted or args.pdf).expanduser().resolve() if not args.object_code else None
        output = Path(args.output).expanduser().resolve()
        if (output/'pipeline_manifest.json').exists() and not args.resume:
            raise PipelineError('Output run exists; use --resume or choose a new directory')
        if output.exists() and not (output/'pipeline_manifest.json').exists() and any(output.iterdir()):
            raise PipelineError('Pipeline output directory must be empty or an explicit resumable run')
        config = None
        provider = getattr(args, 'llm_provider', None)
        if provider and not args.allow_external_llm:
            raise PipelineError('A provider requires live mode')
        provider = provider or 'openrouter'
        if provider != 'openrouter':
            raise PipelineError('Only --llm-provider openrouter is supported')
        if args.allow_external_llm:
            load_local_env(args.env_file)
            config = OpenRouterConfig.from_env()
        local_files = {'profile':Path(args.profile), 'template':template}
        if source:
            local_files['source'] = source
            if args.metadata:
                local_files['metadata'] = Path(args.metadata)
        for key in ('discovery','semantic_mapping','engineering_semantics','llm_suggestions','standard_applications'):
            if getattr(args,key,None):
                local_files[key] = Path(getattr(args,key))
        if args.refine_regions:
            local_files['refinement'] = Path(args.refine_regions)
        if args.ocr_cache:
            local_files['ocr_cache'] = Path(args.ocr_cache)
        if args.extracted and args.ocr_cache:
            raise PipelineError('--ocr-cache requires PDF or AIS source, not --extracted')
        context = {'pipeline_version':1, 'files':{
            name:{'path':str(path.resolve()),'sha256':file_hash(path)} for name,path in local_files.items()},
            'source_mode':'aisks' if args.object_code else ('extracted' if args.extracted else 'pdf'),
            'object_code':args.object_code,'pd_id':args.pd_id,'sheet':args.sheet,
            'ocr':{'engine':'paddle','dpi':args.dpi,'limit':args.limit,'max_pixels':args.max_pixels},
            'pdf_only':bool(getattr(args, 'pdf_only', False)),
            'replay_llm':replay, 'no_review_workbook':bool(getattr(args,'no_review_workbook',False)),
            'require_notes':bool(getattr(args, 'require_notes', False)),
            'verify_numeric':args.verify_numeric,'insecure_ais_https':args.insecure,
            'with_catalogs':args.with_catalogs,'db_limit':args.db_limit,
            'llm':{'enabled':args.allow_external_llm,'model':config.model if config else None,
                   'base_url':config.base_url if config else None,
                   'mode':'injected' if client is not None else 'configured_client'},
            'completion_identity':completion_identity()}
        with PipelineRun(output, context) as run:
            stage = 'source'
            if args.object_code:
                # AIS always performs its own current-object/PD checks. Its
                # nested ingest artifacts remain independently hash-bound.
                ns = argparse.Namespace(**vars(args))
                ns.output = str(output/'ingest')
                ns.ocr='none'; ns.ocr_pages=None; ns.max_pages=10000
                ns.table_layouts={}; ns.sag_factor=None
                _aisks_ingest(ns)
                source = output/'ingest/extracted_document.json'
                metadata = output/'ingest/project_metadata.json'
            else:
                metadata = Path(args.metadata) if args.metadata else None
            stage = 'ocr'
            pdf_source = output/'ingest/source.pdf' if args.object_code else source
            ocr_reused = bool(args.extracted or args.ocr_cache)
            if args.ocr_cache:
                cached = _read(args.ocr_cache)
                _coverage(cached)
                if cached['document']['sha256'] != file_hash(pdf_source):
                    raise PipelineError('OCR cache belongs to a different PDF')
                source = Path(args.ocr_cache)
            elif not args.extracted:
                source = pdf_source
                import fitz
                with fitz.open(source) as pdf:
                    page_count = len(pdf)
                def extract(target):
                    _extract(argparse.Namespace(input=str(source),output=str(target),
                        render_dir=str(output/'renders'),checkpoint_dir=str(output/'ocr_checkpoint'),
                        ocr='paddle',dpi=args.dpi,limit=args.limit,ocr_pages=None,
                        max_pages=page_count,max_pixels=args.max_pixels,table_layouts={}))
                source = run.artifact('extracted_document.json', extract)
            extracted = _read(source)
            readable = _coverage(extracted)
            metadata_value = load_project_metadata(metadata,expected_document_sha256=extracted['document']['sha256']) if metadata else None
            # Refinement and numeric readback use the path inside the extraction.
            # Verify those bytes even when a matching PDF was supplied separately.
            original = Path(extracted['document']['path']).expanduser()
            if not original.is_file() or file_hash(original) != extracted['document']['sha256']:
                raise PipelineError('Original PDF is missing or does not match extracted evidence')
            stage = 'refinement'
            def prepare(target):
                document = extracted
                if args.refine_regions:
                    from .ocr_refinement import refine_ocr_regions, TesseractTableRecognizer
                    document = refine_ocr_regions(document,_read(args.refine_regions),
                        output_dir=output/'ocr_refinement',recognizer=TesseractTableRecognizer())
                _coverage(document)
                _write(target,document)
            prepared_path = run.artifact('prepared_document.json',prepare)
            prepared = _read(prepared_path)
            discovery_path = None
            actual_client = client
            if config and client is None:
                actual_client = OpenRouterClient(config)
            generic = bool(getattr(args,'discovery',None)) or prepared['document']['sha256'] != '161c0310679bc018945aa070d5f794c8161ffca4011c341acea76dadcc808594'
            if generic:
                if not args.allow_external_llm and not replay:
                    raise PipelineError('Generic pipeline requires mandatory LLM discovery; no deterministic fallback')
                stage = 'object_discovery'
                from .discovery import run_discovery, validate_discovery
                def discover(target):
                    artifact = (_read(args.discovery) if getattr(args,'discovery',None) else
                        run_discovery(prepared,actual_client,model=config.model,
                                      checkpoint_dir=output/'discovery_checkpoint'))
                    validate_discovery(prepared,artifact)
                    _write(target,artifact)
                discovery_path = run.artifact('object_discovery.json',discover)
            stage = 'completion_preflight'
            from .completion import prepare_completion

            baseline, _, baseline_review = prepare_completion(prepared, metadata_value, profile, sheet=args.sheet,
                discovery=_read(discovery_path) if discovery_path else None)
            from .support_identity import engineering_parent_context
            engineering_context = engineering_parent_context(baseline, baseline_review)
            engineering_context['known_entities'].extend(
                {'entity_id': e['entity_id'], 'kind': e['entity_type'],
                 'label': metadata_value['object_code'] if metadata_value and e['entity_type'] == 'project'
                          else e['entity_id']}
                for e in baseline['entities'] if e['entity_type'] != 'support')
            engineering_context.update(logical_rows=baseline_review['logical_engineering_rows'],
                                       plan_bound_materials=baseline_review['plan_bound_materials'])
            run.artifact('engineering_context.json', lambda target:_write(target, engineering_context))
            stage = 'llm'
            suggestions_path = local_files.get('llm_suggestions')
            engineering_path = local_files.get('engineering_semantics')
            semantic_path = local_files.get('semantic_mapping')
            if config is not None:
                from .llm_batch import run_llm_batches

                def suggestions():
                    return run_llm_batches(prepared, actual_client, model=config.model,
                                           checkpoint_dir=output/'llm_checkpoint')

                if generic:
                    from .semantic_mapping import build_context
                    semantic_context = build_context(prepared, profile, args.sheet, _read(discovery_path))
                else:
                    semantic_context = None
                suggestions_path = run.artifact('llm_suggestions.json', lambda target:_write(target,
                    suggestions()))
                require_valid('llm_suggestions',_read(suggestions_path))
                stage = 'engineering_llm'
                from .engineering_semantics import run_engineering_semantics
                engineering_path = run.artifact('engineering_semantics.json', lambda target:_write(target,
                    run_engineering_semantics(prepared, actual_client, model=config.model,
                        context=engineering_context, checkpoint_dir=output/'engineering_checkpoint')))
                if generic:
                    stage = 'semantic_mapping'
                    from .semantic_mapping import run_semantic_mapping
                    semantic_path = run.artifact('semantic_mapping.json', lambda target:_write(target,
                        run_semantic_mapping(prepared, actual_client, model=config.model,
                            profile=profile, sheet=args.sheet, context=semantic_context,
                            checkpoint_dir=output/'semantic_checkpoint')))
            stage = 'excel'
            destination = output
            def complete(target):
                if list(destination.glob('filled.*')):
                    raise PipelineError('Uncommitted Excel outputs exist; refusing to overwrite')
                _complete(argparse.Namespace(input=str(prepared_path),metadata=str(metadata) if metadata else None,
                    profile=args.profile,template=args.template,sheet=args.sheet,
                    output=str(destination/'filled.xlsx'),refine_regions=None,
                    verify_numeric=args.verify_numeric,
                    pdf_only=bool(getattr(args, 'pdf_only', False)),
                    require_notes=bool(getattr(args, 'require_notes', False)),
                    no_review_workbook=bool(getattr(args,'no_review_workbook',False)),
                    standard_applications=getattr(args,'standard_applications',None),
                    semantic_mapping=str(semantic_path) if semantic_path else None,
                    discovery=str(discovery_path) if discovery_path else None,
                    llm_suggestions=str(suggestions_path) if suggestions_path else None,
                    engineering_semantics=str(engineering_path) if engineering_path else None))
                from openpyxl import load_workbook
                trace=_read(destination/'filled.mapping_trace.json')
                validation=_read(destination/'filled.validation_report.json')
                require_valid('mapping_trace',trace)
                require_valid('validation_report',validation)
                workbook=load_workbook(destination/'filled.xlsx')
                for entry in trace['entries']:
                    if str(workbook[entry['sheet']][entry['cell']].value) != str(entry['value']):
                        raise PipelineError('Excel readback differs from mapping trace')
                workbook.close()
                if validation['template_integrity'] != 'passed':
                    raise PipelineError('Template integrity check did not pass')
                review=_read(destination/'filled.review.json')
                result={'output':str(destination/'filled.xlsx'),'readable_pages':readable,
                    'total_pages':prepared['document']['page_count'],'writes':len(trace['entries']),
                    'ocr_reused':ocr_reused,
                    'template_integrity':validation['template_integrity'],
                    'llm_status':'replay' if replay else ('completed' if suggestions_path else 'disabled_explicitly'),
                    'semantic_mapping_status':'replay' if replay else ('completed' if semantic_path else 'not_run'),
                    'semantic_model':_read(semantic_path)['model'] if semantic_path else None,
                    'provider':provider if config else None,
                    'model':config.model if config else None,
                    'provider_mode':'replay' if replay else ('injected' if client is not None else ('real_client' if config else None)),
                    'llm_suggestions':len(_read(suggestions_path)['suggestions']) if suggestions_path else 0,
                    'llm_application':review.get('llm_application'),
                    'engineering_status':('completed_with_rejections' if _read(engineering_path).get('rejected_items')
                                          else 'completed') if engineering_path else 'disabled_explicitly',
                    'engineering_rejected':len(_read(engineering_path).get('rejected_items',[])) if engineering_path else 0,
                    'engineering_items':len(_read(engineering_path)['items']) if engineering_path else 0,
                    'discovery_status':'completed' if discovery_path else 'legacy_havan_only',
                    'scope':('LLM discovery / single-primary-line pilot / ' if generic else 'Havan pilot / ')+args.sheet}
                outputs = {p.name: file_hash(p) for p in destination.iterdir() if p.is_file() and
                           (p.name.startswith('filled.') or p.name in {'llm_suggestions.json',
                                                                      'semantic_mapping.json',
                                                                      'engineering_semantics.json'})}
                _write(target, {'directory': '.', 'outputs': outputs, 'result': result,
                                'checkpoints': {}, 'stopped_at': None})
            completion=run.artifact('completion.json',complete)
            payload=_read(completion)
            _check_outputs(destination,payload)
            return payload['result']
    except PipelineError:
        raise
    except (Exception,) as error:
        # DB/provider exceptions may embed DSNs, SQL or echoed response bodies.
        # Their raw message/traceback is intentionally not copied into reports.
        raise PipelineError(f'Pipeline stage {stage} failed ({type(error).__name__}); '
                            'verified checkpoints retained, no silent fallback') from None
