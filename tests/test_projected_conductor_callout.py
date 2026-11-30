import hashlib

import pymupdf
import pytest

from ai36_pdf.conductor_scope import UNPROVEN_REASON, main_conductor_admission
from ai36_pdf.support_identity import LineWriteGuard


@pytest.mark.parametrize('case', ['project', 'other_feeder', 'other_station', 'demolition',
                                  'no_contact', 'no_pdf_identity', 'ambiguous_branch'])
def test_paired_vector_callout_requires_project_feeder_and_connected_leader(tmp_path, case):
    pdf = tmp_path / 'plan.pdf'
    with pymupdf.open() as doc:
        page = doc.new_page(width=400, height=400)
        black, blue = (0, 0, 0), (0, 0, 1)
        page.draw_line((180, 85), (360, 85), color=black)
        page.draw_line((180, 85), (130 if case != 'no_contact' else 123, 140), color=black)
        page.draw_line((180, 85), (100, 170), color=black)
        page.draw_line((70, 170), (115, 170), color=black)
        page.draw_line((130, 115), (130, 175), color=blue)
        page.draw_line((130, 175), (110, 195), color=blue)
        if case == 'ambiguous_branch':
            page.draw_line((180, 85), (120, 157), color=black)
        doc.save(pdf)
    suffix = {'other_feeder': 'ф.03 ПС Сосново', 'other_station': 'ф.02 ПС Берёзово'}
    texts = ['проектир. ВЛ3-10кВ ' + suffix.get(case, 'ф.02 ПС Сосново'),
             'СИП-3 3x(1x95), L=0.062км.', 'демонтаж СИП-3 1x95 L=0.025км.']
    records = {}
    for i, text in enumerate(texts):
        ref = f'p1:ocr:{i}'
        records[ref] = dict(evidence_id=ref, page=1, source='ocr', block_index=i,
                            bbox_px=[181, 50 + 18*i, 310, 66 + 18*i], text=text)
    guard = LineWriteGuard(records, ['Реконструкция ВЛ-10кВ ф.02 ПС Сосново'])
    item = dict(evidence_refs=['p1:ocr:2' if case == 'demolition' else 'p1:ocr:1'],
                raw_value='СИП-3 1x95' if case == 'demolition' else 'СИП-3 3x(1x95)')
    sha = hashlib.sha256(pdf.read_bytes()).hexdigest()
    extracted = dict(document=dict(path=str(pdf), sha256=sha if case != 'no_pdf_identity' else '0'*64),
                     pages=[dict(page=1, render=dict(dpi=72))])
    reason, _, proof = main_conductor_admission(item, records, [], guard, extracted=extracted)
    if case == 'project':
        assert reason is None
        assert proof['role'] == 'projected_conductor_vector_callout'
        assert [r['evidence_id'] for r in proof['sources']] == ['p1:ocr:0', 'p1:ocr:1', 'p1:ocr:2']
        assert proof['geometry']['document_sha256'] == sha
    else:
        assert (reason, proof) == (UNPROVEN_REASON, None)
