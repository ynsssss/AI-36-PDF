import pytest

from ai36_pdf.cli import build_parser


def test_project_mode_does_not_require_a_sheet():
    args = build_parser().parse_args(['run', '--project', '--pdf', 'input.pdf',
        '--profile', 'profile.json', '--template', 'blank.xlsx', '--output', 'run', '--without-llm'])
    assert args.project and args.sheet is None


def test_two_named_and_one_unnamed_terminal_stations_remain_separate():
    from ai36_pdf.project_route_statements import statement_routes
    def clause(terminal):
        return ('Строительство ВЛ 10 кВ от оп. №62 ВЛ 10 кВ ф. 3 ПС «Источник» '
                'до проектируемой СТП' + terminal)
    sources = {str(i): {'method': 'native_text', 'page': i, 'text': clause(terminal)}
               for i, terminal in enumerate((' №101', ' №102', ''), 1)}
    routes, _, _ = statement_routes('a' * 64, sources, distinct_sections=True)
    assert len(routes) == len({r['id'] for r in routes}) == 3
    assert {tuple(r['refs']) for r in routes} == {('1',), ('2',), ('3',)}


def test_oversize_scan_uses_real_local_ocr(tmp_path):
    import shutil
    import fitz
    from ai36_pdf.pdf_extract import PDFExtractConfig, extract_pdf
    from ai36_pdf.project_ocr import ProjectTesseract
    if shutil.which('tesseract') is None:
        pytest.skip('local tesseract required')
    pdf = fitz.open()
    page = pdf.new_page(width=1500, height=600)
    page.insert_text((1000, 330), 'ENGINEERING DATA', fontsize=36)
    scan = fitz.open()
    scan.new_page(width=1500, height=600).insert_image(page.rect, pixmap=page.get_pixmap())
    source = tmp_path / 'scan.pdf'
    scan.save(source)
    doc = extract_pdf(source, render_dir=tmp_path/'renders', ocr_adapter=ProjectTesseract(),
                      config=PDFExtractConfig(render_dpi=144, max_pixels=750_000, tile_oversize=True))
    page = doc['pages'][0]
    assert page['ocr']['status'] == 'success'
    assert any('ENGINEERING' in b['text'] and b['bbox_px'][0] > 1800 for b in page['ocr']['blocks'])
    import json
    manifest = json.loads((tmp_path/'renders/checkpoint/manifest.json').read_text())
    assert manifest['identity']['tile_oversize'] is True


def test_model_only_admits_literal_scoped_engineering_fields():
    from ai36_pdf.project_model import validate_items
    owner = {'id': 'A', 'name': 'ВЛ 10 кВ ф.3 ПС Источник', 'refs': ['p1:native_text:0']}
    ref = 'p2:native_text:0'
    records = [{'ref': ref, 'page': 2, 'text': 'ВЛ 10 кВ ф.3 ПС Источник; длина основного провода 35 м'}]
    base = {'owner_id': 'A', 'field': 'length.wire_km', 'raw': '35 м', 'refs': [ref]}
    facts, review = validate_items({'items': [base, {**base, 'owner_id':'B'}, {**base, 'raw':'5 м'},
        {**base, 'field':'length.route_km'}]}, records, [owner])
    assert [(f['value'], f['unit']) for f in facts] == [(0.035, 'км')]
    assert len(review) == 3


def test_named_and_unnamed_ends_do_not_turn_mark_disagreement_into_two_confirmed_values():
    from ai36_pdf.project_route_statements import statement_routes
    lines = ['Строительство ВЛ 10 кВ проводом марки ВЛЗ 50 мм2 от оп. №62 ВЛ 10 кВ ф. 3 ПС «Источник» до проектируемой СТП',
             'Строительство ВЛ 10 кВ проводом марки СИП 3х50 от оп. №63 ВЛ 10 кВ ф. 3 ПС «Источник» до проектируемой СТП №101']
    records = {str(i): {'method':'native_text','page':i,'text':line} for i,line in enumerate(lines,1)}
    routes, notes, _ = statement_routes('a' * 64, records, distinct_sections=True)
    assert len(routes) == 2
    assert all('conductor.mark' not in r['readings'] and 'conductor.mark' in r['held_fields'] for r in routes)
    assert any(set(n['refs']) == {'1','2'} for n in notes)


def test_equal_lengths_are_not_counted_twice_for_a_possible_overlap():
    from ai36_pdf.project_route_statements import statement_routes
    prefix = 'Строительство ВЛ 10 кВ от оп. №62 ВЛ 10 кВ ф. 3 ПС «Источник» до проектируемой СТП'
    sources = {
        'a': {'method':'native_text','page':1,'text':prefix + '; длина трассы 300 м.'},
        'b': {'method':'native_text','page':2,'text':prefix + ' №101; длина трассы 0,300 км.'},
    }
    (unnumbered, numbered), _, _ = statement_routes('a' * 64, sources, distinct_sections=True)
    assert 'length.route_km' in unnumbered['held_fields'] and not unnumbered['readings']
    assert '300 м' in unnumbered['source_clauses'][0]
    assert numbered['readings']['length.route_km'][0]['value'] == .3


def test_model_batch_does_not_repeat_a_request_after_an_ambiguous_failure(tmp_path, monkeypatch):
    from ai36_pdf import project_run
    from ai36_pdf.openrouter import OpenRouterError
    from ai36_pdf.pipeline import PipelineRun
    records = [{'page': i, 'ref': f'p{i}:native_text:0', 'text': f'Страница {i}'} for i in (1, 2)]
    index = {r['ref']: r for r in records}
    monkeypatch.setattr(project_run, 'requests',
                        lambda *_args, **_kwargs: [(str(r['page']), r['ref'], [r]) for r in records])
    class Client:
        def __init__(self, fail):
            self.fail = fail
            self.seen = []
        def complete_json(self, ref):
            if self.fail and ref == 'p2:native_text:0':
                raise OpenRouterError('OpenRouter network request failed or timed out')
            self.seen.append(ref)
            return {'items':[]}
    first, second = Client(True), Client(False)
    def work(client, path=tmp_path, replay=None):
        with PipelineRun(path, {}) as run:
            return project_run._model(run,index,[],{1:'native_text',2:'native_text'},client=client,
                                      cfg=None,stop=None,replay=replay,input_id='test')[2]
    assert [r['status'] for r in work(first)] == ['validated','pending']
    assert first.seen == ['p1:native_text:0']
    # The interrupted request left an attempt marker but no response. Resume
    # must not spend on the same source text again even with a healthy client.
    assert [r['status'] for r in work(second)] == ['validated','pending']
    assert second.seen == []


def test_model_batch_replays_saved_answers_without_contacting_the_provider(tmp_path, monkeypatch):
    from ai36_pdf import project_run
    from ai36_pdf.pipeline import PipelineRun
    records = [{'page': i, 'ref': f'p{i}:native_text:0', 'text': f'Страница {i}'} for i in (1, 2)]
    index = {r['ref']: r for r in records}
    monkeypatch.setattr(project_run, 'requests',
                        lambda *_args, **_kwargs: [(str(r['page']), r['ref'], [r]) for r in records])
    class Config:
        model = 'test-model'
        base_url = 'https://openrouter.ai/api/v1'
    class Client:
        provider = 'openrouter'
        config = Config()
        def __init__(self):
            self.seen = []
        def complete_json(self, ref):
            self.seen.append(ref)
            return {'items':[]}
    first = Client()
    with PipelineRun(tmp_path, {}) as run:
        statuses = project_run._model(run,index,[],{1:'native_text',2:'native_text'},client=first,
                                      cfg=None,stop=None,replay=None,input_id='test')[2]
    assert [r['status'] for r in statuses] == ['validated','validated']
    assert first.seen == ['p1:native_text:0','p2:native_text:0']
    import json
    artifacts = json.loads((tmp_path/'pipeline_manifest.json').read_text())['artifacts']
    with PipelineRun(tmp_path/'replay', {}) as run:
        replayed = project_run._model(run,index,[],{1:'native_text',2:'native_text'},client=None,
            cfg=None,stop=None,replay=(tmp_path,artifacts),input_id='test',
            identity={'provider':'openrouter','model':'test-model',
                      'endpoint':'https://openrouter.ai/api/v1'})[2]
    assert [r['status'] for r in replayed] == ['validated','validated']

