"""Read actual scanned page 3 of the bundled PDF with the production adapter."""
import argparse
import hashlib
import json
import re
from pathlib import Path

import pymupdf
from ai36_pdf.pdf_extract import PDFExtractConfig, extract_pdf
from ai36_pdf.project_ocr import ProjectTesseract


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('pdf', type=Path)
    parser.add_argument('output', type=Path, help='new directory')
    args = parser.parse_args()
    with args.pdf.open('rb') as stream:
        assert hashlib.file_digest(stream, 'sha256').hexdigest() == '51ac0276ead2c74228457a2b24c7355921bebe432e73a776a7eb93ef74c9cfb9'
    args.output.mkdir(parents=True, exist_ok=False)
    single = args.output / 'page-03.pdf'
    with pymupdf.open(args.pdf) as src, pymupdf.open() as dst:
        assert not src[2].get_text().strip() and src[2].get_images()
        dst.insert_pdf(src, from_page=2, to_page=2)
        dst.save(single)
    doc = extract_pdf(single, render_dir=args.output/'renders', ocr_adapter=ProjectTesseract(),
                      config=PDFExtractConfig(render_dpi=150, max_pages=1, tile_oversize=True,
                                              checkpoint_dir=args.output/'ocr_checkpoint'))
    page, = doc['pages']
    blocks = page['ocr']['blocks']; text = ' '.join(b['text'] for b in blocks)
    if page['native_text']['status'] != 'empty' or page['ocr']['status'] != 'success' or len(re.findall(r'[А-Яа-яЁё]{3,}', text)) < 5:
        raise RuntimeError('Real scan did not yield enough Cyrillic text')
    (args.output/'recognized.json').write_text(json.dumps(doc, ensure_ascii=False), encoding='utf-8')
    print(f'PDF page 3: empty native text; {len(blocks)} fresh OCR blocks; {args.output}/recognized.json')


if __name__ == '__main__':
    main()
