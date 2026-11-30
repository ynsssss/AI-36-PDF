"""Compare a newly written book with the reference AFTER the run."""
import argparse
import hashlib
import json
from pathlib import Path
from openpyxl import load_workbook


def check(output, expected):
    def digest(p):
        with p.open('rb') as stream:
            return hashlib.file_digest(stream, 'sha256').hexdigest()
    report = json.loads((output/'project_report.json').read_bytes())
    assert report['processing_status'] == 'partial' and report['exports']['template_integrity'] == 'passed'
    assert not report['manual_review_used'] and not report['saved_base_used']
    assert report['model_batches'] == [] and report['accepted_model_candidates'] == 0
    assert report['unprocessed_pages'] == [] and report['page_count'] == 49
    assert not list(output.glob('batch-*.json')) and report['workbook_sha256'] == digest(output/'project.xlsx')
    actual, ref = (load_workbook(p, data_only=False) for p in [output/'project.xlsx', expected/'project.xlsx'])
    def cells(ws):
        return {c.coordinate:(c.value,c.data_type,c.style_id,(c.comment.text,c.comment.author) if c.comment else None)
                for row in ws for c in row if c.value is not None or c.has_style or c.comment}
    try:
        assert actual.sheetnames == ref.sheetnames
        for sheet in ref.sheetnames:
            a,b = actual[sheet],ref[sheet]
            if a.merged_cells != b.merged_cells or cells(a) != cells(b):
                raise ValueError(f'Book differs from reference: {sheet}')
        assert actual['ВЛ-0,4кВ']['AC4'].value == 0.295
        audit=json.loads((output/'project.project.json').read_bytes())
        assert audit['writes'] == json.loads((expected/'writes.json').read_bytes())
        assert all(actual[w['sheet']][w['cell']].value == w['value'] for w in audit['writes'])
        print(f'{len(actual.sheetnames)} sheets match; {len(audit["writes"])} registered writes; local extraction only.')
    finally:
        actual.close(); ref.close()


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('output',type=Path)
    p.add_argument('--expected',type=Path,default=Path('example/expected'))
    args=p.parse_args(); check(args.output,args.expected)
