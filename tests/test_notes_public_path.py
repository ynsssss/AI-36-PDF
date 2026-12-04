"""Public saved-artifact PDF-only Notes acceptance, not a provider run."""
import json
from hashlib import sha256
from pathlib import Path

import pytest
from openpyxl import load_workbook

from ai36_pdf.cli import main
from ai36_pdf.template import derive_blank_template
from fixture_gate import require

ROOT=Path(__file__).resolve().parents[1]
SHEET='ВЛ-0,4кВ'


def note_profile(tmp_path):
    old=json.loads((ROOT/'artifacts/templates/canonical_template_profile.v7.json').read_text())
    blank=tmp_path/'notes-blank.xlsx'
    profile=derive_blank_template(ROOT/'artifacts/templates/canonical_blank.v7.xlsx',blank,
        template_id='notes-contract-v8',notes_sheets=[SHEET],parent_profile=old,
        body_start_rows={s:v['body_start_row'] for s,v in old['sheets'].items()})
    path=tmp_path/'notes-profile.json'; path.write_text(json.dumps(profile,ensure_ascii=False))
    assert profile['parent_blank_template_sha256']==old['blank_template_sha256']
    assert profile['source_workbook_sha256']==old['source_workbook_sha256']
    return blank,path


def test_notes_derivation_preserves_all_original_cell_styles(tmp_path):
    blank,profile_path=note_profile(tmp_path)
    old_profile=json.loads((ROOT/'artifacts/templates/canonical_template_profile.v7.json').read_text())
    new_profile=json.loads(profile_path.read_text())
    for name, sheet in old_profile['integrity_snapshot']['sheets'].items():
        for old_row,new_row in zip(sheet['header_styles'],new_profile['integrity_snapshot']['sheets'][name]['header_styles']):
            assert old_row==new_row[:len(old_row)]
    old=load_workbook(ROOT/'artifacts/templates/canonical_blank.v7.xlsx')
    new=load_workbook(blank)
    for name in old.sheetnames:
        for row in old[name]:
            for cell in row:
                actual=new[name][cell.coordinate]
                assert (cell.value,cell._style)==(actual.value,actual._style),(name,cell.coordinate)
    old.close(); new.close()


@pytest.mark.parametrize('plan', ['verified', 'absent', 'wrong-feeder', 'wrong-render', 'missing-label', 'wrong-box'])
def test_real_ilyin_unknowns_reach_literal_notes_via_public_pipeline(tmp_path, plan):
    from PIL import Image

    blank,profile=note_profile(tmp_path)
    output=tmp_path/'filled.xlsx'
    extracted=require('artifacts/aisks/ilyin_pd7117118.v1/full_ocr/extracted_document.json')
    args=['complete',str(extracted),
        '--metadata',str(ROOT/'artifacts/aisks/ilyin_pd7117118.v1/project_metadata.json'),
        '--discovery',str(ROOT/'tests/fixtures/stage_c/ilyin_discovery.json'),
        '--visual-corrections',str(ROOT/'tests/fixtures/stage_c/visual_corrections.json'),
        '--template',str(blank),'--profile',str(profile),'--sheet',SHEET,'--pdf-only','--require-notes','--output',str(output)]
    if plan != 'absent':
        reviewed=json.loads((ROOT/'tests/fixtures/stage_c/ilyin_support_plan.json').read_text())
        doc=json.loads(extracted.read_text())
        for record in reviewed['verified_plan_bindings']:
            render=doc['pages'][record['page']-1]['render']['path']
            crop=tmp_path/f"p{record['page']}.png"
            with Image.open(render) as image:
                image.crop(record['crop_bbox_px']).save(crop)
            record.update(crop_path=str(crop),crop_sha256=sha256(crop.read_bytes()).hexdigest())
            if plan == 'wrong-feeder':
                record['evidence'][0]['text']=record['evidence'][0]['text'].replace('Л.1','Л.2')
            elif plan == 'wrong-render':
                record['render_sha256']='0'*64
            elif plan == 'missing-label':
                record['label_evidence']={r: span for r, span in record['label_evidence'].items()
                                          if r.endswith('_n1') or r == 'p25:ocr:75'}
            elif plan == 'wrong-box':
                next(iter(record['label_evidence'].values()))['bbox_px'][0]+=1
        plan_path=tmp_path/'reviewed-plan.json'
        plan_path.write_text(json.dumps(reviewed,ensure_ascii=False))
        args+=['--plan-bindings',str(plan_path)]
    assert main(args)==0
    review=json.loads(output.with_suffix('.review.json').read_text())
    trace=json.loads(output.with_suffix('.mapping_trace.json').read_text())['entries']
    notes=review['notes']; coverage=review['notes_coverage']
    assert notes and any('2/4,0' in n['raw_text'] for n in notes)
    assert {n['note_id'] for n in notes}=={n['note_id'] for n in coverage}
    assert all(n['representation_status']=='represented_in_notes' for n in coverage)
    wb=load_workbook(output)
    assert wb[SHEET]['AW1'].value=='Примечания'
    for t in trace:
        actual=wb[t['sheet']][t['cell']].value
        if t['field_key']=='review.notes':
            assert actual==t['value'] and len(actual.encode('utf-16-le'))//2<=32767
            if t['row_role']=='document_notes':
                assert all(wb[SHEET].cell(t['row'],c).value is None for c in range(1,49))
    assert '2/4,0' in ''.join(t['value'] for t in trace if t['field_key']=='review.notes')
    old=json.loads((ROOT/'tests/fixtures/stage_c/ilyin_mapping_trace.json').read_text())['entries']
    engineering=[t for t in trace if t['field_key']!='review.notes']
    key=lambda t:(t['entity_id'],t['field_key'],t['semantic_header_path'],str(t['value']))
    kept={'verified':{'№1','№2','№4'},'missing-label':{'№1'}}.get(plan,set())
    assert sorted(map(key, engineering))==sorted(key(t) for t in old if not t['entity_id'].startswith('support:')
        or '№'+t['entity_id'].rsplit(':',1)[1] in kept)
    facts=json.loads(output.with_suffix('.facts.json').read_text())
    owners={e['entity_id']:e for e in facts['entities']}
    labels=[f for f in facts['facts'] if f['field_key']=='support.drawing_label']
    assert {f['normalized_value'] for f in labels if f['status']=='present'}=={'№1','№2','№4'}
    assert {f['normalized_value'] for f in labels if owners[f['entity_id']]['parent_entity_id']=='line:1'}==kept
    for t in engineering:
        cell=wb[t['sheet']][t['cell']]
        assert not isinstance(cell, tuple), 'Each mapped write must address one cell'
        if t['field_key'] in {'line.nominal_voltage_kv','length.route_km','length.wire_km','project.voltage_level_kv'}:
            assert (cell.value,cell.data_type)==(float(t['value']),'n')
        else:
            assert cell.value==t['value']
        if t['field_key']=='support.drawing_label':
            assert {p['page'] for p in t['provenance']}=={24,25}
            assert all(p['config']['reviewed_support_route']['page']==p['page'] for p in t['provenance'])
    wb.close()


def test_run_forwards_notes_and_resumes_offline(tmp_path, monkeypatch):
    require('artifacts/aisks/havan/pipeline.v5/prepared_document.json')
    import socket
    def deny(*args, **kwargs):
        raise AssertionError('External network forbidden during Notes replay')
    monkeypatch.setattr(socket.socket,'connect',deny)
    blank,profile=note_profile(tmp_path)
    output=tmp_path/'run'
    args=['run','--extracted',str(ROOT/'artifacts/aisks/havan/pipeline.v5/prepared_document.json'),
        '--metadata',str(ROOT/'artifacts/aisks/havan/project_metadata.json'),
        '--template',str(blank),'--profile',str(profile),'--sheet',SHEET,
        '--pdf-only','--require-notes','--without-llm','--no-numeric-check','--output',str(output)]
    assert main(args)==0
    review=json.loads((output/'filled.review.json').read_text())
    assert review['notes_coverage'] and review['notes']
    before={str(p.relative_to(output)):p.read_bytes() for p in output.rglob('*') if p.is_file()}
    assert main(args+['--resume'])==0
    assert before=={str(p.relative_to(output)):p.read_bytes() for p in output.rglob('*') if p.is_file()}
    assert main([a for a in args if a!='--require-notes']+['--resume'])==1
    assert before=={str(p.relative_to(output)):p.read_bytes() for p in output.rglob('*') if p.is_file()}


def test_public_required_notes_refuses_legacy_profile_before_output(tmp_path):
    require('artifacts/aisks/havan/pipeline.v5/prepared_document.json')
    args=['complete',str(ROOT/'artifacts/aisks/havan/pipeline.v5/prepared_document.json'),
        '--metadata',str(ROOT/'artifacts/aisks/havan/project_metadata.json'),
        '--template',str(ROOT/'artifacts/templates/canonical_blank.v7.xlsx'),
        '--profile',str(ROOT/'artifacts/templates/canonical_template_profile.v7.json'),
        '--sheet',SHEET,'--pdf-only','--require-notes','--output',str(tmp_path/'forbidden.xlsx')]
    with pytest.raises(ValueError,match='Notes'):
        main(args)
    assert not (tmp_path/'forbidden.xlsx').exists()
