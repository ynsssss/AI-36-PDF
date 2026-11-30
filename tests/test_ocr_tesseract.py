from types import SimpleNamespace
from unittest.mock import patch
import pytest
from PIL import Image
from ai36_pdf.ocr_tesseract import TesseractOCRAdapter


@pytest.mark.parametrize('size,expected', [((100,200),'3'),((200,100),'11')])
def test_full_page_adapter_keeps_geometry_and_orientation_config(tmp_path,size,expected):
    path=tmp_path/'page.png';Image.new('RGB',size,'white').save(path)
    tsv='level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n5\t1\t1\t1\t1\t1\t10\t20\t30\t10\t90\tП11\n'
    with patch('ai36_pdf.ocr_tesseract.subprocess.run',return_value=SimpleNamespace(stdout=tsv)) as run:
        blocks=TesseractOCRAdapter().recognize(path,page=1,config={'psm':3,'landscape_psm':11})
    assert run.call_args.args[0][-2:]==[expected,'tsv']
    assert blocks[0]['text']=='П11' and blocks[0]['bbox_px']==[10,20,40,30]


def test_unsupported_config_never_invokes_process(tmp_path):
    path=tmp_path/'page.png';Image.new('RGB',(10,20),'white').save(path)
    with patch('ai36_pdf.ocr_tesseract.subprocess.run') as run, pytest.raises(ValueError):
        TesseractOCRAdapter().recognize(path,page=1,config={'languages':'unknown'})
    run.assert_not_called()
