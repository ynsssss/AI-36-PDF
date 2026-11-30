"""A plan leader identifies the circuit; the voltage group alone never does."""
import json
from pathlib import Path

import pymupdf
import pytest
from openpyxl import load_workbook

from ai36_pdf.cli import main

ROOT = Path(__file__).resolve().parents[1]
T = ROOT / 'artifacts/templates'
PDF = ROOT / 'artifacts/deliveries/batch5_20261103.v1/incoming/7161761/source.pdf'


@pytest.mark.parametrize('graphics', [True, False])
def test_terminal_pole_on_named_lv_path(tmp_path, graphics):
    if not PDF.is_file():
        pytest.skip('local original PDF required')
    pdf = tmp_path / 'pages.pdf'
    with pymupdf.open(PDF) as doc:
        doc.select([12, 27, 41])  # retain CAD layers while changing document identity
        if not graphics:
            # Remove the wiring stroke at a point between symbols. Keep literal texts.
            page = doc[1]
            page.add_redact_annot(pymupdf.Rect(335.7, 685.7, 336.8, 686.5))
            page.apply_redactions(images=0, graphics=2, text=1)
            assert 'Шифр 25.0017-08' in page.get_text() and '12\nА23' in page.get_text()
        doc.save(pdf)
    out = tmp_path / 'result'
    main(['run', '--project', '--pdf-only', '--without-llm', '--pdf', str(pdf), '--output', str(out),
          '--template', str(T/'canonical_blank.v11.xlsx'), '--profile', str(T/'canonical_template_profile.v11.json')])
    audit = json.loads((out/'project.project.json').read_bytes())
    writes = [w for w in audit['writes'] if w['row_role'] == 'support']
    marks = [w for w in writes if w['field_key'] == 'support.plan_mark']
    wb = load_workbook(out/'project.xlsx')
    try:
        ws = wb['ВЛ-0,4кВ']
        assert ws['AC4'].value == 0.295 and ws['T4'].value is None
        if not graphics:
            assert not writes and ws['T5'].value is None
            return
        terminal, = audit['terminal_supports']
        mark, = [w for w in marks if w['entity_id'] == terminal['entity_id']]
        assert mark['sheet'] == ws.title and mark['row'] > 4
        row = mark['row']; owner = mark['entity_id']
        assert all(w['row_entity_id'] == w['entity_id'] for w in writes)
        assert ws[f'O{row}'].value == 'Проектная опора №12' and ws[f'P{row}'].value == 'А23'
        assert (ws[f'T{row}'].value, ws[f'T{row}'].data_type) == (2, 'n')
        assert all(ws[f'{c}{row}'].value is None for c in ('R','S','W'))
        proof, = audit['terminal_supports']
        assert proof['entity_id'] == owner and proof['route_id'] == next(r['id'] for r in audit['routes'] if r['sheet']==ws.title)
        assert len(set(proof['path_ids'].values())) == 4
        assert proof['page'] == 2 and {'p2:native_text:94', 'p2:native_text:147', 'p2:native_text:159', 'p2:native_text:160'} <= set(proof['refs'])
        bends = audit.get('bend_supports', [])
        b, = bends  # №1 touches the red curved stroke; it is not auto-assigned
        assert b['number']==3 and len(marks)==2
        found, = [w for w in marks if w['entity_id'] == b['entity_id']]; r = found['row']
        assert b['route_id'] == proof['route_id'] and r != row
        assert ws[f'O{r}'].value == 'Проектная опора №3' and ws[f'P{r}'].value == 'УА23*'
        assert (ws[f'T{r}'].value, ws[f'T{r}'].data_type) == (3, 'n')
        assert all(ws[f'{c}{r}'].value is None for c in ('Q','R','S','W'))
        for pole, dest, description in ((proof,row,160),(b,r,164)):
            for col,field,value in (('U','support.pole_mark','СВЗ 95-3.5'),
                                    ('V','support.kind','Анкерная'),('X','support.anchor_required','Да')):
                addr = col+str(dest)
                assert (ws[addr].value,ws[addr].data_type)==(value,'s')
                write, = [w for w in writes if w['entity_id']==pole['entity_id'] and w['field_key']==field]
                assert write['cell']==addr and write['sheet']==ws.title
                fact, = [f for f in audit['facts'] if f['fact_id']==write['fact_id']]
                assert f'p2:native_text:{description}' in {p['ref'] for p in fact['provenance']}
                assert 'Анкерная' in fact['raw_value'] and 'СВЗ 95-3.5' in fact['raw_value']
        assert {w['sheet'] for w in writes}=={ws.title}  # №3 and №12 repeat in the HV schedule
        assert b['geometry_pt']['pole_tip'] == b['geometry_pt']['line_vertices'][b['vertex_index']]
        assert b['path_ids']['line'] == proof['path_ids']['line']
        assert {'p2:native_text:79','p2:native_text:163','p2:native_text:164'} <= set(b['refs'])
    finally:
        wb.close()


@pytest.mark.parametrize(('last_row','reject','expected'), [
    (123, None, {12:'written', 3:'written'}),
    (5, None, {12:'written', 3:'no_free_row'}),
    (4, None, {12:'no_free_row', 3:'no_free_row'}),
    (3, None, {12:'no_line_header', 3:'no_line_header'}),
    (123, 'posts', {12:'mapping_rejected', 3:'mapping_rejected'}),
    pytest.param(123, 'lv_header', {12:'no_line_header', 3:'no_line_header'}, id='rejected-lv-header'),
    pytest.param(123, 'hv_header', {12:'written', 3:'written'}, id='unrelated-rejected-header'),
])
def test_support_export_distinguishes_detection_from_placement(tmp_path, monkeypatch, last_row, reject, expected):
    if not PDF.is_file():
        pytest.skip('local original PDF required')
    pdf = tmp_path/'pages.pdf'
    with pymupdf.open(PDF) as doc:
        doc.select([7,12,27,41]); doc.save(pdf)
    profile = json.loads((T/'canonical_template_profile.v11.json').read_bytes())
    sheet = 'ВЛ-0,4кВ'
    profile['sheets'][sheet]['notes']['engineering_body_end_row'] = last_row
    hv = 'ВЛ-6-10кВ'
    blocked = {'lv_header':sheet,'hv_header':hv}.get(reject)
    if blocked:
        profile['sheets'][blocked]['allowed_write_cells'].remove('O4')
    profile_path = tmp_path/'profile.json'; profile_path.write_text(json.dumps(profile))
    if reject=='posts':  # exercise the actual mapper rejecting just one field
        from ai36_pdf.mapping import _APPROVED_HEADERS
        monkeypatch.delitem(_APPROVED_HEADERS, 'support.pole_count')
    out = tmp_path/'out'
    main(['run','--project','--pdf-only','--without-llm','--pdf',str(pdf),'--output',str(out),
          '--template',str(T/'canonical_blank.v11.xlsx'),'--profile',str(profile_path)])
    audit = json.loads((out/'project.project.json').read_bytes())
    report = json.loads((out/'project_report.json').read_bytes())
    proofs = audit['terminal_supports'] + audit['bend_supports']
    assert sorted(p['number'] for p in proofs) == [3,12]
    wb = load_workbook(out/'project.xlsx')
    try:
        notes_rows = list(wb['Примечания и источники'].values)
        if blocked:
            other = hv if blocked==sheet else sheet
            assert wb[blocked]['O4'].value is None and wb[other]['O4'].value
            assert any(i['code']=='TARGET_CELL_FORBIDDEN' for i in audit['mapping_issues'])
            assert not [w for w in audit['writes'] if w['sheet']==blocked]
            assert wb[hv]['K4'].value==(10 if blocked==sheet else None)
            assert wb[sheet]['AC4'].value==(0.295 if blocked==hv else None)
        for p in proofs:
            reason = expected[p['number']]; row = 5 if p['number']==12 else 6
            cells = {'support.drawing_label':f'O{row}','support.plan_mark':f'P{row}',
                     'support.pole_count':f'T{row}','support.pole_mark':f'U{row}',
                     'support.kind':f'V{row}','support.anchor_required':f'X{row}'}
            expected_cells = cells if reason=='written' else ({k:v for k,v in cells.items() if k!='support.pole_count'}
                                                              if reason=='mapping_rejected' else {})
            pos = p['placement']
            state = 'written' if reason=='written' else 'partial' if expected_cells else 'not_written'
            assert (pos['status'],pos['reason'],pos['sheet']) == (state,None if reason=='written' else reason,sheet)
            assert pos['written_cells']==expected_cells and set(pos['missing_fields'])==cells.keys()-expected_cells.keys()
            assert {w['field_key']:w['cell'] for w in audit['writes'] if w['entity_id']==p['entity_id']} == expected_cells
            for field,addr in cells.items():
                c = wb[sheet][addr]; assert (c.value is not None)==(field in expected_cells)
            notes = [n for n in audit['notes'] if n.get('entity_id')==p['entity_id']]
            if reason=='written':
                assert not notes
            else:
                note, = notes
                assert note['refs']==p['refs'] and note['text']==p['raw']
                assert str(p['number']) in note['owner'] and p['mark'] in note['text']
                assert any(n[:3]==(note['owner'],note['text'],note['reason']) for n in notes_rows)
        counts = report['cad_support_placement']
        assert counts == {'detected':2,'written':sum(v=='written' for v in expected.values()),
                          'partial':sum(v=='mapping_rejected' for v in expected.values()),
                          'not_written':sum(v in ('no_free_row','no_line_header') for v in expected.values())}
    finally:
        wb.close()


@pytest.mark.parametrize('case', ['absent_pole_leader','different_path','legend_only','duplicate_path',
                                  'other_station','second_lv_caption','wrong_series','no_legend',
                                  'branch','crossing','other_electric_layer','disjoint_foreign_caption',
                                  'unstarred','no_bend_symbol','no_red_contour'])
def test_partial_or_competing_chain_does_not_bind(case):
    from ai36_pdf.project_terminal_support import plan_supports
    from ai36_pdf.project_document_facts import extract_project_facts
    from ai36_pdf.project_routes import discover, evidence_index
    from ai36_pdf.pdf_extract import extract_pdf
    from unittest.mock import patch

    if not PDF.is_file():
        pytest.skip('local original PDF required')
    # Mutate only the chosen source channel, retaining the other evidence and ledger.
    with pymupdf.open(PDF) as source:
        paths = source[27].get_drawings()
    doc = extract_pdf(PDF)
    index = evidence_index(doc); routes, _, _ = discover(doc,index,distinct_sections=True)
    facts = extract_project_facts(doc,routes,index)
    assert any(f.get('support_numbers') == [12] for f in facts)
    from ai36_pdf import project_terminal_support as ts
    original_blocks = ts._page_blocks
    def blocks(page, index):
        result = original_blocks(page,index)
        for r in result:
            if r['ref'].endswith(':206') and case in ('other_station','wrong_series'):
                r['text'] = r['text'].replace('СТП-162','СТП-1621') if case=='other_station' else r['text'].replace('25.0017','25.00171')
            if r['ref'].endswith(':211') and case=='no_legend':
                r['text'] = 'Условные обозначения кабелей'
            if r['ref'].endswith(':79') and case=='unstarred':
                r['text'] = r['text'].replace('УА23*','УА23')
        if case == 'second_lv_caption':
            cap = next(r for r in result if r['ref'].endswith(':94'))
            result.append(dict(cap, ref='foreign',text=cap['text'].replace('СТП-162','СТП-1621')))
        if case == 'disjoint_foreign_caption':
            cap = next(r for r in result if r['ref'].endswith(':94'))
            result.append(dict(cap, ref='foreign', box=[v+1000 for v in cap['box']],
                               text=cap['text'].replace('СТП-162','СТП-163'),layout=None))
        return result
    if case=='absent_pole_leader':
        paths = [p for p in paths if p['seqno'] != 14100]
    if case=='different_path':
        path = next(p for p in paths if p['seqno']==14100)
        # Still near the endpoint, no longer connected to its centre.
        kind,start,end = path['items'][0]; path['items'][0]=(kind,start+pymupdf.Point(1,1),end)
    if case=='legend_only':
        paths = [p for p in paths if p['seqno']!=9327]
    if case=='duplicate_path':
        paths.append(dict(next(p for p in paths if p['seqno']==9133),seqno=99999))
    if case in ('branch','crossing','other_electric_layer'):
        path = next(p for p in paths if p['seqno']==9133)
        bend = path['items'][1][2]; offset = pymupdf.Point(12,10)
        a,b = bend if case=='branch' else bend-offset,bend+offset
        paths.append(dict(path,seqno=99999,items=[('l',a,b)],rect=pymupdf.Rect(a,b),
                          layer='1Электрика' if case=='other_electric_layer' else path['layer']))
    if case in ('no_bend_symbol','no_red_contour'):
        seqno = 9319 if case=='no_bend_symbol' else 13578
        paths = [p for p in paths if p['seqno']!=seqno]
    with patch.object(ts,'_page_blocks',blocks), patch.object(pymupdf.Page,'get_drawings',return_value=paths):
        expected = {3} if case in ('absent_pole_leader','different_path','legend_only') else set()
        if case in ('branch','crossing','other_electric_layer','unstarred','no_bend_symbol'):
            expected = {12}
        if case=='no_red_contour':
            expected = {1,3,12}  # counterfactual, not a claim about the original
        assert {p['number'] for p in plan_supports(PDF,index,routes,facts)} == expected
