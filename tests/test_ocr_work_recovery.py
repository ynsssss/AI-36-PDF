"""Real saved OCR: table discovery must not silently repair numeric readings."""
import json
from pathlib import Path
from ai36_pdf.logical_engineering_rows import reconstruct_engineering_rows


def test_footer_work_title_and_number_header_recover_source_rows():
    saved = json.loads((Path(__file__).parent / 'fixtures/ocr_work_7161756_p37.json').read_text())
    doc = {'document': {'sha256': saved['document_sha256']}, 'pages': [saved['page']]}
    result = reconstruct_engineering_rows(doc)
    rows = result['rows']
    assert rows
    first = next(row for row in rows if 'Строительная длина' in row.get('description_raw', ''))
    assert first['quantity_raw'] == '28'
    assert 'Монтажные работы' not in first['description_raw']
    cabinet = next(row for row in rows if 'HKS-WUY' in row.get('description_raw', ''))
    assert 'mom №55' in cabinet['description_raw']
    # The original image reads 1, but recovery must preserve raw OCR 4.
    assert cabinet['quantity_raw'] == '4'
    assert not any('HKS-WUY' in row.get('description_raw', '')
                   and 'Присоединение жил' in row.get('description_raw', '') for row in rows)
