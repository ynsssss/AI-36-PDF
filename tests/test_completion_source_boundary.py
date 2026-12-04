import contextlib
import hashlib
import io
import json
from pathlib import Path

import pytest
from openpyxl import load_workbook

from ai36_pdf.cli import main
from fixture_gate import missing

pytestmark = pytest.mark.skipif(
    missing('artifacts/aisks/havan/pipeline.v4/prepared_document.json'),
    reason='local customer artifact unavailable')


def test_pdf_only_export_excludes_ais_cells_and_binds_review_to_final_workbook(tmp_path):
    root=Path(__file__).resolve().parents[1]
    output=tmp_path/'pdf-only.xlsx'
    with contextlib.redirect_stdout(io.StringIO()):
        assert main(['complete',str(root/'artifacts/aisks/havan/pipeline.v4/prepared_document.json'),
            '--metadata',str(root/'artifacts/aisks/havan/project_metadata.json'),
            '--profile',str(root/'artifacts/templates/canonical_template_profile.v7.json'),
            '--template',str(root/'artifacts/templates/canonical_blank.v7.xlsx'),
            '--sheet','ВЛ-0,4кВ','--pdf-only','--output',str(output)])==0
    book=load_workbook(output); sheet=book['ВЛ-0,4кВ']
    assert sheet['E4'].value is None
    assert sheet['C4'].comment is not None
    assert 'source_conflict' in sheet['C4'].comment.text
    assert all(sheet[f'Y{r}'].value is None for r in range(4,9))
    review=json.loads(output.with_suffix('.review.json').read_text())
    review_book=load_workbook(output.with_suffix('.review.xlsx'))
    assert 'Технические задачи' in review_book.sheetnames
    assert review_book['Технические задачи'].max_row > 1
    review_book.close()
    assert next(c for c in review['cell_coverage'] if c['cell']=='E4')['status']=='not_applicable'
    digest=hashlib.sha256(output.read_bytes()).hexdigest()
    assert review['output_workbook']['sha256']==digest
    verification=json.loads(output.with_suffix('.verification.json').read_text())
    assert verification['output_workbook']['sha256']==digest
    from ai36_pdf.completion_identity import completion_identity
    assert verification['completion_identity']==completion_identity()
    for name, value in verification['sidecar_sha256'].items():
        assert hashlib.sha256((output.parent/name).read_bytes()).hexdigest()==value
    assert verification['source_boundary']['mode']=='pdf_only'
    assert verification['source_boundary']['generated_ordinal_cells']==['ВЛ-0,4кВ!A4']
