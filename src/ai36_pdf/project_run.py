"""Orchestrate a PDF-only project from immutable source through one verified workbook."""
from argparse import Namespace
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time

from .aisks import AISError
from .completion_identity import completion_identity
from .llm_batch import _digest
from .llm_adjudication import build_packets, collect_cases, collect_fact_cases
from .openrouter import OpenRouterClient, OpenRouterConfig, OpenRouterError, load_local_env
from .pdf_extract import PDFExtractConfig, extract_pdf
from .pipeline import PipelineError, PipelineRun, _read, _write, file_hash
from .project_book import project_book
from .project_cable_journal import native_journal
from .project_climate_table import numbered_climate_tables
from .project_dedicated_feeder import attach_dedicated_marks
from .project_model import requests, validate_items
from .project_ocr import ProjectTesseract
from .project_routes import discover, evidence_index
from .project_wire_extent import attach_wire_extents
from .validation import require_valid

STATUS = {'partial':'Частично завершено', 'completed':'Завершено', 'failed':'Не удалось получить пригодный результат'}


def _pages(doc, count):
    if [p['page'] for p in doc['pages']] != list(range(1, count+1)) or doc['document']['page_count'] != count:
        raise PipelineError('Нарушена нумерация страниц извлечённого документа.')
    channels, missing = {}, []
    for p in doc['pages']:
        native, ocr = p['native_text'], p['ocr']
        if native['status'] == 'usable' and native.get('blocks'):
            channels[p['page']] = 'native_text'
        elif ocr['status'] == 'success' and ocr.get('blocks'):
            channels[p['page']] = 'ocr'
        else:
            missing.append({'page':p['page'], 'reason':ocr.get('error') or 'Нет пригодного текста.'})
    return channels, missing


def _artifacts(path):
    manifest = _read(path/'pipeline_manifest.json')
    if manifest['context'].get('project_mode') != 1:
        raise PipelineError('Каталог не является запуском run --project.')
    return manifest['artifacts']


def _verified(path, artifacts, name):
    file = path/name
    if file.is_symlink() or not file.is_file() or file_hash(file) != artifacts.get(name):
        raise PipelineError('Контрольная сумма артефакта не совпадает: '+name)
    return file


def _identity(client, cfg, *, live_provider=None):
    """Provider identity that must survive checkpoints, resume and replay."""
    config = getattr(client, 'config', None) if client is not None else cfg
    provider = getattr(client, 'provider', None) if client is not None else (
        'openrouter' if cfg is not None else None)
    if provider is None:
        provider = live_provider or ('injected' if client is not None else None)
    model = getattr(config, 'model', None)
    if client is not None and not (isinstance(model, str) and model):
        model = 'injected'
    return {'provider':provider, 'model':model,
            'endpoint':getattr(config, 'base_url', None)}


def _same_identity(identity, checkpoint):
    return all(checkpoint.get(key) == identity.get(key)
               for key in ('provider','model','endpoint'))


def _model(run, index, routes, scopes, *, client, cfg, stop, replay, input_id, blocked=None, identity=None):
    facts, review, coverage = [], [], []
    identity = identity or _identity(client, cfg)
    limit_reason = blocked
    if client is None and cfg is None and replay is None and blocked is None:
        return facts, review, coverage, 'Обработка моделью не запрошена (--without-llm).'
    if blocked:
        return facts, review, coverage, blocked
    planned = requests(index, routes, provider=identity.get('provider'),
                       model=identity.get('model'), endpoint=identity.get('endpoint'))
    if not planned:
        return facts, review, coverage, blocked or 'Нет пригодных фрагментов для модели.'
    if not (isinstance(identity.get('model'), str) and identity['model']):
        return facts, review, coverage, 'Идентичность модели провайдера не установлена; запросы не отправлялись.'
    if cfg and not client:
        client = OpenRouterClient(cfg)
    allowed = {'p'+str(p)+':'+name for p,name in scopes.items()}
    for key, messages, records in planned:
        coverage_row = {'request_sha256':key, 'pages':sorted({r['page'] for r in records}),
                        'evidence_refs':list(dict.fromkeys(r['ref'] for r in records)), 'status':'pending'}
        coverage.append(coverage_row)
        name = 'batch-'+input_id+'-'+key+'.json'
        attempt = 'batch-'+input_id+'-'+key+'.attempt.json'
        if replay and name in replay[1]:
            checkpoint = _read(_verified(*replay, name))
        elif name in run.manifest['artifacts']:
            checkpoint = _read(run.output/name)
        elif (run.output/name).exists() or (run.output/name).is_symlink():
            raise PipelineError('Неучтённый ответ провайдера уже существует; продолжение запрещено.')
        elif attempt in run.manifest['artifacts']:
            # A request was started but its outcome was never checkpointed.
            # Retrying could bill the same source text twice.
            limit_reason = limit_reason or 'Предыдущий запрос к провайдеру завершился неоднозначно; повтор не выполняется.'
            continue
        elif client is not None and limit_reason is None:
            marker = {'request_sha256':key, 'provider':identity.get('provider'),
                      'model':identity.get('model'), 'endpoint':identity.get('endpoint'),
                      'status':'request_started'}
            run.artifact(attempt, lambda path:_write(path, marker))
            try:
                answer = client.complete_json(messages)
            except OpenRouterError as error:
                limit_reason = str(error)
                continue
            checkpoint = {'request_sha256':key, 'answer':answer, 'provider_response':getattr(client,'last_response_metadata', {}),
                          'provider_mode':'live' if isinstance(client, OpenRouterClient) else 'injected',
                          'provider':identity.get('provider'), 'model':identity.get('model'),
                          'endpoint':identity.get('endpoint')}
            run.artifact(name, lambda path:_write(path, checkpoint))
        else:
            limit_reason = limit_reason or 'Для части запланированных запросов сохранённых ответов нет.'
            continue
        if checkpoint.get('request_sha256') != key:
            raise PipelineError('Идентификатор сохранённого запроса не совпадает.')
        if not _same_identity(identity, checkpoint):
            raise PipelineError('Сохранённый запрос принадлежит другому провайдеру, модели или точке доступа.')
        coverage_row['provider_response'] = checkpoint['provider_response']
        coverage_row['provider_mode'] = checkpoint['provider_mode']
        try:
            new_facts, errors = validate_items(checkpoint['answer'], records, routes)
        except ValueError:
            coverage_row['status'] = 'invalid_model_envelope'
            continue
        coverage_row['status'] = 'validated'
        for fact in new_facts:
            if any(':'.join(r.split(':')[:2]) in allowed for r in fact['refs']):
                facts.append(fact)
        for error in errors:
            error['batch_request_sha256'] = key
            error['proposal_id'] = f"{key[:12]}-P{error.get('position', 0):04d}"
        review.extend(errors)
    return facts, review, coverage, limit_reason


def _material_rows(pdf, doc, index):
    from .logical_engineering_rows import reconstruct_engineering_rows
    from decimal import Decimal
    from functools import lru_cache
    import pymupdf
    import re
    result = {}
    diagnostics = []
    with pymupdf.open(pdf) as original:
        @lru_cache(maxsize=1)
        def layout(page):
            src = original[page-1]
            if src.rotation:
                return None
            rules = [(a.x, min(a.y,b.y), max(a.y,b.y))
                     for path in src.get_drawings() for kind, *points in path['items'] if kind == 'l'
                     for a,b in [points] if a.x == b.x and a.y != b.y]
            return src.get_text('words'), rules
        items = reconstruct_engineering_rows(doc, native_layout=layout)
    if file_hash(pdf) != doc['document']['sha256']:
        raise PipelineError('PDF изменился при чтении спецификаций.')
    for row in items['rows']:
        method = row['evidence_source']
        prefix = 'native_' if method == 'native_text' else ''
        refs = [f'p{row["page"]}:{method}:{i}' for i in dict.fromkeys(
            row.get(prefix+'block_indices', []) + row.get(prefix+'header_block_indices', []))]
        unit, qty = row['unit_raw'], row['quantity_raw']
        if (row['item_kind'] != 'specification_row' or row['status'] != 'readable' or not refs
                or any(r not in index for r in refs) or not unit or not qty or not row['description_raw']):
            if refs and all(r in index for r in refs):
                diagnostics.append({'owner':'Ведомость / спецификация', 'text':row['raw_text'], 'refs':refs,
                    'reason':'Строка не включена в расход материалов: объём работ, неясное чтение или область применения.'})
            continue
        amount = Decimal(qty.replace(',','.'))
        dimension = re.sub(r'[\s.]', '', unit.casefold())
        if dimension not in {'шт','компл','комплект','м','км','м2','м²','м3','м³','кг','т','упак','уп','рул','л'} or amount <= 0 or (dimension == 'шт' and amount % 1):
            diagnostics.append({'owner':'Спецификация','text':row['raw_text'],'refs':refs,
                                'reason':'Значение или единица расхода требуют проверки.'})
            continue
        scope = 'Спецификация проекта' if row['scope'] in {'equipment','project_total'} else 'Типовая область; не распределено по объектам'
        mark = ' — '.join(filter(None,(row['mark_raw'],row['description_raw'])))
        # Do not add or allocate repeated positions from different presentations.
        key = (row['scope'], ' '.join(mark.casefold().split()), dimension, amount)
        entry = result.setdefault(key, {'scope':scope,'category':'Прочее','mark':mark,'quantity':float(amount),
            'unit':unit,'basis':'Только по этой строке спецификации; не распределено по опорам.', 'refs':[], 'link':None})
        entry['refs'] = list(dict.fromkeys(entry['refs'] + refs))
        if row.get('composite_proof', {}).get('native_word_geometry'):
            entry.setdefault('layout_proofs', []).append({'page': row['page'], **row['composite_proof']})
    return list(result.values()), diagnostics


def _apparatus_ledger(pdf, doc, index, scopes):
    from .apparatus_ledger_tables import collect_apparatus_ledger_tables
    from .pdf_extract import sha256_file

    candidates = set()
    for page in doc['pages']:
        if scopes.get(page['page']) != 'native_text':
            continue
        text = ' '.join(block['text'] for block in page['native_text']['blocks']).casefold()
        if 'ведомост' in text and 'аппарат' in text:
            candidates.add(page['page'])
    # The caller already verified the bytes. Use its current PDF path, not
    # the historical path copied into an OCR cache or a portable replay.
    current = {**doc, 'document':{**doc['document'], 'path':str(pdf)}}
    ledger = collect_apparatus_ledger_tables(current, pages=candidates)
    if candidates and sha256_file(pdf) != doc['document']['sha256']:
        raise PipelineError('PDF изменился при чтении ведомости аппаратов.')
    for row in ledger['rows']:
        page = row['page']
        refs = [f'p{page}:native_text:{i}' for i in row['native_block_indices']]
        row['source_refs'] = [ref for ref in refs if ref in index]
        row['publishable'] = (row['status']=='verified_source' and bool(refs)
                              and len(row['source_refs'])==len(refs) and bool(row['name_raw'])
                              and type(row['count_value']) is int and row['count_value'] > 0)
        name = (row['name_raw'] or '').casefold()
        mark = (row['mark_raw'] or '').casefold()
        # An aligned «Заземление опор» row counts a scope of works, not an
        # installed device per pole. Its original count stays in the appendix.
        row['is_grounding_scope'] = name.startswith('заземление ')
        row['local_one_per_support'] = (row['publishable'] and not row['is_grounding_scope']
            and bool(mark) and not mark.startswith('см.') and row['mark_status']=='designation_ok'
            and row['enumeration_status']=='count_matches_enumeration')
    return ledger


def _publish(run, ordinal, args, prepared, report, output_data):
    suffix = '' if ordinal == 1 else f'.{ordinal:04d}'
    workbook = 'project'+suffix+'.xlsx'
    auditname = 'project'+suffix+'.project.json'
    reportname = 'project_report'+suffix+'.json'

    with TemporaryDirectory(prefix='.book-', dir=run.output) as staged:
        if output_data is not None:
            stage = Path(staged)/workbook
            audit = project_book(Namespace(pdf=args.pdf, template=args.template, profile=args.profile,
                prepared=prepared, prepared_sha256=file_hash(prepared), base=None, review=None, output=stage), automatic=output_data)
            report.update(exports=audit['validation'], protected_sheet_readback=True,
                          cad_support_placement=audit['cad_support_placement'],
                          workbook_sha256=audit['xlsx_sha256'], coverage_by_sheet={s:{
                              'routes':sum(r['sheet']==s for r in audit['routes']),
                              'template_writes':sum(w['sheet']==s for w in audit['writes']),
                              'appendix_facts':sum(p.get('sheet')==s for p in audit['project_facts'])}
                              for s in _read(args.profile)['sheets']}, audit=str(run.output/auditname))
            run.artifact(workbook, lambda path:os.link(stage, path))
            run.artifact(auditname, lambda path:os.link(stage.with_suffix('.project.json'), path))
        report.update(output=str(run.output/workbook) if output_data is not None else None,
                      report=str(run.output/reportname))
        run.artifact(reportname, lambda path:_write(path, report))
    return {'processing_status':report['processing_status'], 'output':report['output'], 'report':report['report']}


def run_project(args, *, client=None):
    """Live calls use only the consented OpenRouter client; injection is for tests."""
    replay_dir = getattr(args,'project_replay_from',None)
    if (not args.pdf or args.sheet or any(getattr(args,k,None) for k in (
            'object_code','extracted','metadata','discovery','semantic_mapping','llm_suggestions','engineering_semantics',
            'standard_applications','insecure','with_catalogs','pd_id','refine_regions'))):
        raise PipelineError('Режим --project принимает исходный --pdf без однолистовых входов и АИС.')
    if bool(replay_dir) != args.replay_llm or (replay_dir and args.ocr_cache):
        raise PipelineError('Для офлайн-повтора проекта используйте --replay-llm --project-replay-from DIR без --ocr-cache.')
    provider = getattr(args, 'llm_provider', None)
    if args.allow_external_llm and provider not in (None, 'openrouter'):
        raise PipelineError('Для живого режима --project разрешён только --llm-provider openrouter.')
    if not args.allow_external_llm and provider:
        raise PipelineError('Параметр --llm-provider допустим только при --allow-external-llm.')
    cfg, credential_error = None, None
    try:
        from pymupdf import open as open_pdf
        pdf, template, profile, output = (Path(p).expanduser().resolve() for p in (args.pdf, args.template, args.profile, args.output))
        digest = file_hash(pdf)
        layout = _read(profile)
        require_valid('template_profile', layout)
        if file_hash(template) != layout['blank_template_sha256']:
            raise PipelineError('Хеш шаблона не совпадает с зарегистрированным профилем.')
        with open_pdf(pdf) as p:
            if not p.is_pdf or p.needs_pass or not len(p):
                raise PipelineError('Нужен доступный незашифрованный PDF с хотя бы одной страницей.')
            page_count = len(p)
        if args.allow_external_llm and client is None:
            try:
                load_local_env(getattr(args, 'env_file', None))
                cfg = OpenRouterConfig.from_env()
            except (ValueError, RuntimeError) as error:
                credential_error = str(error)
        replay = None
        replay_context = None
        if replay_dir:
            path = Path(replay_dir).expanduser().resolve()
            replay = (path,_artifacts(path))
            replay_context = _read(path/'pipeline_manifest.json').get('context') or {}
        if replay:
            identity = dict(replay_context.get('llm') or {})
            if identity.get('provider') not in (None, 'openrouter'):
                raise PipelineError('Каталог повтора создан другим провайдером.')
        else:
            identity = _identity(client, cfg,
                                 live_provider='openrouter' if args.allow_external_llm else None)
        cache = Path(args.ocr_cache).expanduser().resolve() if args.ocr_cache else None
        context = {'project_mode':1,'pdf_sha256':digest,'profile_sha256':file_hash(profile),
            'template_sha256':layout['blank_template_sha256'], 'completion_identity':completion_identity(),
            'ocr':{'dpi':args.dpi,'max_pixels':args.max_pixels}, 'cache_sha256':file_hash(cache) if cache else None,
            'replay_sha256':file_hash(replay[0]/'pipeline_manifest.json') if replay else None,
            'llm':identity,
            'llm_mode':'injected' if client is not None else 'live' if args.allow_external_llm else 'replay' if replay else 'none'}
        existing = (output/'pipeline_manifest.json').is_file()
        if existing != bool(args.resume) or (not existing and output.exists() and any(output.iterdir())):
            raise PipelineError('Укажите новый пустой каталог или продолжите существующий запуск с --resume.')
        with PipelineRun(output,context) as run:
            previous = sorted((n for n in run.manifest['artifacts'] if n.startswith('project_report')), key=lambda n:(len(n),n))
            latest = _read(output/previous[-1]) if previous else None
            ordinal = 1 + len(previous)
            if latest and not latest['unprocessed_pages'] and (not args.allow_external_llm or latest['processing_status'] == 'completed'):
                return {k:latest[k] for k in ('processing_status','output','report')}
            if replay:
                docs = sorted(n for n in replay[1] if n.startswith('prepared-'))
                if not docs:
                    raise PipelineError('В каталоге повтора нет подготовленного документа.')
                saved_reports = sorted((n for n in replay[1] if n.startswith('project_report')), key=lambda n:(len(n),n))
                if not saved_reports:
                    raise PipelineError('В каталоге повтора нет опубликованного отчёта.')
                doc_name = _read(_verified(*replay, saved_reports[-1]))['prepared_artifact']
                doc = _read(_verified(*replay, doc_name))
            elif cache:
                doc = _read(cache)
            elif latest and not latest['unprocessed_pages']:
                doc = _read(output/latest['prepared_artifact'])
            else:
                doc = extract_pdf(pdf, render_dir=output/'renders', ocr_adapter=ProjectTesseract(),
                    config=PDFExtractConfig(render_dpi=args.dpi, max_pages=page_count, max_pixels=args.max_pixels,
                      checkpoint_dir=output/'ocr_checkpoint', tile_oversize=True, render_native=False))
            require_valid('extracted_document', doc)
            if doc['document']['sha256'] != digest or file_hash(pdf) != digest:
                raise PipelineError('Хеш извлечения не совпадает с PDF, либо PDF изменился в процессе.')
            scopes, missing = _pages(doc, page_count)
            input_id = _digest({'pages':doc['pages'], 'document_sha256':digest})
            prepared = run.artifact(f'prepared-{input_id}.json', lambda path:_write(path,doc))
            index = {r:v for r,v in evidence_index(doc).items() if v['method'] == scopes.get(v['page'])}
            journal, journal_notes = native_journal(pdf, doc)
            index.update(journal)
            routes, notes, stations = discover(doc,index,distinct_sections=True)
            notes.extend(journal_notes)
            # Build review packets before later stages append corroborating
            # clauses to existing notes; that keeps one text fragment per ref.
            note_cases = collect_cases(notes, index)
            facts, review, coverage, model_reason = _model(run,index,routes,scopes,client=client,cfg=cfg,
                stop=latest['stopped_at'] if latest else None,replay=replay,input_id=input_id,
                blocked=credential_error,identity=identity)
            for fact in facts:
                route = next(r for r in routes if r['id'] == fact['owner_id'])
                if fact['field'] not in route.get('held_fields', []):
                    route['readings'].setdefault(fact['field'], []).append(fact)
            attach_dedicated_marks(routes, index, notes)
            attach_wire_extents(pdf, index, routes, notes)
            from .form_tables import cell_records, collect_forms
            from .project_document_facts import extract_project_facts
            forms = collect_forms(pdf, raster=bool(getattr(args, 'table_cells_raster', False)))
            # Drawn cells are evidence in their own right: scanned ВОР facts
            # cite them directly, and the workbook audit resolves every ref
            # through the same index as text blocks.
            if forms:
                index.update(cell_records(forms))
            local_facts = extract_project_facts(doc,routes,index,climate_tables=numbered_climate_tables(pdf,doc,index),
                                                forms=forms)
            from .table_work_quantities import attach_model_references
            from .work_grid import verified_work_rows
            local_facts = verified_work_rows(pdf, local_facts, forms=forms)
            local_facts, table_work = attach_model_references(local_facts, review)
            adjudication = build_packets(note_cases + collect_fact_cases(local_facts, index))
            apparatus = _apparatus_ledger(pdf,doc,index,scopes)
            apparatus_count = sum(r['publishable'] for r in apparatus['rows'])
            materials, material_notes = _material_rows(pdf,doc,index)
            notes.extend(material_notes)
            has_values = bool(routes or any(not (f.get('unassigned') or f.get('withheld_reason')) for f in local_facts)
                              or materials or apparatus_count)
            unprocessed = ['ocr'] if missing else []
            if model_reason or any(r['status']!='validated' for r in coverage):
                unprocessed.append('engineering_model')
            status = 'failed' if not has_values else 'partial' if unprocessed else 'completed'
            report = {'processing_status':status,'pdf_sha256':digest,'source':'PDF only','prepared_artifact':prepared.name,
                'page_count':page_count,'page_channels':scopes,'unprocessed_pages':missing,'unfinished_stages':unprocessed,
                'model_batches':coverage,'model_reason':model_reason,'llm':identity,'locally_extracted_facts':len(local_facts),
                'adjudication_packets':len(adjudication),
                'table_cells_facts':sum(1 for f in local_facts if f.get('cells')),
                'table_cells_evidence':sum(len(f.get('cells') or ()) for f in local_facts),
                'table_cells_review':sum(len(f.get('cell_review') or ()) for f in local_facts),
                'table_work_facts':table_work['facts'],'table_work_model_refs':table_work['matched_model_refs'],
                'table_work_rejected_owners':len(table_work['rejected_owners']),
                'accepted_model_candidates':len(facts),'material_positions':len(materials),'routes':len(routes),
                'apparatus_ledger_rows':apparatus_count,
                'apparatus_rows_with_local_distribution':sum(r['local_one_per_support'] for r in apparatus['rows']),
                'saved_base_used':False,'manual_review_used':False,
                'stopped_at':time.time() if unprocessed else None}
            signature = _digest([prepared.name, coverage, model_reason, status, identity, table_work['identity'],
                                  [packet['id'] for packet in adjudication]])
            report['result_identity'] = signature
            if latest and latest.get('result_identity') == signature:
                return {k:latest[k] for k in ('processing_status','output','report')}
            auto = {'index':index,'routes':routes,'notes':notes,'stations':stations,'facts':local_facts,
                    'materials':materials,'apparatus_ledger':apparatus,
                    'model_review':review,'adjudication_packets':adjudication,
                    'table_work':table_work,'status_label':STATUS[status]} if has_values else None
            return _publish(run,ordinal,args,prepared,report,auto)
    except PipelineError:
        raise
    except (ValueError, OSError, AISError, RuntimeError) as error:
        # Avoid leaking document text or provider response bodies on stderr.
        raise PipelineError(f'Проектный конвейер остановлен: {type(error).__name__}; проверьте PDF, входы и контрольные точки.') from None
