"""Resolve original PDF I/O without changing serialized checkpoint identity."""
from contextvars import ContextVar
from contextlib import contextmanager
from pathlib import Path
import hashlib


_override: ContextVar[tuple[str, Path] | None] = ContextVar('ai36_source_pdf', default=None)


def source_path(document):
    override = _override.get()
    if override is None:
        return document.get('path')
    digest, path = override
    if document.get('sha256') != digest:
        raise ValueError('Source override belongs to another PDF')
    return str(path)


@contextmanager
def relocated_pdf(document, path):
    path = Path(path).resolve()
    with path.open('rb') as f:
        digest = hashlib.file_digest(f, 'sha256').hexdigest()
    if digest != document['sha256']:
        raise ValueError('Original PDF mismatch')
    token = _override.set((digest, path))
    try:
        yield path
    finally:
        _override.reset(token)
