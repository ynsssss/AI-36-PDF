"""Rebuild an extended project book from the portable delivery; no remote access."""
import argparse
import hashlib
import json
from pathlib import Path
import sys


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('bundle', type=Path)
    p.add_argument('document', choices=['7162110', '7161756'])
    p.add_argument('output', type=Path)
    p.add_argument('--pdf', type=Path, help='optional relocated original; must have identical SHA-256')
    args = p.parse_args()
    root = args.bundle.resolve()
    expected = json.loads((root/'manifest.json').read_bytes())
    def digest(path):
        with path.open('rb') as stream:
            return hashlib.file_digest(stream, 'sha256').hexdigest()
    pdf_key = f'inputs/{args.document}/source.pdf'
    for rel, sha in expected.items():
        path = (root/rel).resolve()
        if not path.is_relative_to(root) or Path(rel).is_absolute():
            raise ValueError(f'Unbound member: {rel}')
        if rel == pdf_key and args.pdf: path = args.pdf
        if digest(path) != sha: raise ValueError(f'Bundle SHA mismatch: {rel}')
    sys.path.insert(0,str(root/'src'))
    def offline(event, _):
        if event in {'socket.connect','socket.sendto','socket.getaddrinfo'}:
            raise PermissionError('Offline reproduction')
    sys.addaudithook(offline)
    from ai36_pdf.cli import main as cli
    d = root/'inputs'/args.document
    return cli(['project-book','--pdf',str(args.pdf or root/pdf_key),'--prepared',str(d/'prepared.json'),
                '--prepared-sha256',expected[f'inputs/{args.document}/prepared.json'],
                '--profile',str(root/'artifacts/templates/canonical_template_profile.v10.json'),
                '--template',str(root/'artifacts/templates/canonical_blank.v10.xlsx'),
                '--review',str(d/'review.json'),'--base',str(d/'base/filled.verification.json'),
                '--output',str(args.output)])


if __name__ == '__main__':
    sys.exit(main())
