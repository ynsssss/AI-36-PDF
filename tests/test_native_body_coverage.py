"""A real footer-only native layer must not hide outlined project text."""
from pathlib import Path
import pymupdf

from ai36_pdf.pdf_extract import PDFExtractConfig, extract_pdf

ROOT=Path(__file__).resolve().parents[1]


class ContractOCR:
    def __init__(self):
        self.calls=[]
    def recognize(self,path,*,page,config):
        self.calls.append(page)
        return [{'text':'synthetic OCR contract response, not a real project reading',
                 'bbox_px':[100,100,450,140],'score':0.99}]


def test_real_native_footer_does_not_count_as_readable_project_body(tmp_path):
    original=ROOT/'tests/fixtures/native_footer_7162127.pdf'
    subset=tmp_path/'title.pdf'
    with pymupdf.open(original) as source, pymupdf.open() as target:
        target.insert_pdf(source,from_page=0,to_page=0)
        target.save(subset)
    ocr=ContractOCR()
    result=extract_pdf(subset,render_dir=tmp_path/'renders',ocr_adapter=ocr,
        config=PDFExtractConfig(checkpoint_dir=tmp_path/'checkpoints'))
    assert ocr.calls==[1]
    page=result['pages'][0]
    assert page['native_text']['status']=='suspect'
    assert 'Инв.' in page['native_text']['text']
    assert page['ocr']['status']=='success'
    again=extract_pdf(subset,render_dir=tmp_path/'renders',ocr_adapter=ocr,
        config=PDFExtractConfig(checkpoint_dir=tmp_path/'checkpoints'))
    assert ocr.calls==[1] and again['pages'][0]['ocr']['blocks']==page['ocr']['blocks']


def test_normal_native_body_does_not_require_redundant_ocr(tmp_path):
    path=tmp_path/'body.pdf'
    with pymupdf.open() as document:
        page=document.new_page()
        page.insert_text((72,140),'Readable native project body with full engineering text and units.')
        document.save(path)
    ocr=ContractOCR()
    result=extract_pdf(path,render_dir=tmp_path/'renders',ocr_adapter=ocr)
    assert ocr.calls==[] and result['pages'][0]['native_text']['status']=='usable'
