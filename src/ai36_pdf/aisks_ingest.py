"""Scoped AIS document selection and hash-checked local stage checkpoints."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import tempfile

from .aisks import AISError
from .validation import require_valid


def file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(65536), b''):
            digest.update(block)
    return digest.hexdigest()


def select_document(rows, *, object_code, pd_id=None):
    if not rows or any(row['object_code'] != object_code for row in rows):
        raise AISError('No PDF rows for the requested object, or foreign object rows returned')
    selected = [row for row in rows if pd_id is None or row['pd_id'] == str(pd_id)]
    if not selected:
        raise AISError('Requested PD is not a PDF document of this object')
    if len({row['pd_id'] for row in selected}) != 1:
        raise AISError('Multiple PD documents found; select one with --pd-id')
    keys = ('object_id', 'object_code', 'pd_id', 'pd_number', 'pd_name', 'plan_comissioning_date')
    if any(any(row.get(key) != selected[0].get(key) for key in keys) for row in selected):
        raise AISError('Conflicting metadata for the selected PD')
    return selected


def build_metadata(rows, *, document_sha256):
    row = rows[0]
    payload = {
        'schema_version':'1.0.0', 'source_system':'AIS_KS',
        'source_record_id':f"object:{row['object_id']}:pd:{row['pd_id']}:main",
        'retrieved_at':datetime.now(timezone.utc).isoformat(),
        'source_document_sha256':document_sha256,
        'object_id':row['object_id'], 'object_code':row['object_code'],
        'pd_id':row['pd_id'], 'pd_number':row['pd_number'], 'pd_name':row['pd_name'],
        # The main endpoint does NOT establish which SQL attachment it returned.
        # Candidate file identities remain in the ingest manifest, not provenance.
        'file_ids':[], 'coordinates':{'crs':None, 'axis_order':None, 'zone':None},
        'oo.plan_comissioning_date':row.get('plan_comissioning_date'),
    }
    require_valid('project_metadata', payload)
    return payload


class IngestRun:
    """Only our checkpoint may be replaced; all generated artifacts are exclusive.

    A stage is resumable only after its file hash is committed. An orphan file
    from a crash between publication and checkpoint is rejected, never adopted.
    """
    def __init__(self, output: Path, context: dict):
        self.output = Path(output).expanduser().resolve()
        self.context = context
        self.lock = self.output / '.ingest.lock'
        self.path = self.output / 'ingest_manifest.json'
        self.manifest = {}

    def __enter__(self):
        self.output.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(self.lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            raise AISError('Ingest directory is locked; another or interrupted process owns it') from None
        os.close(fd)
        try:
            if self.path.is_symlink():
                raise AISError('Ingest checkpoint may not be a symbolic link')
            if self.path.exists():
                self.manifest = json.loads(self.path.read_text('utf-8'))
                if (self.manifest.get('schema_version') != '1.0.0'
                        or self.manifest.get('context') != self.context
                        or not isinstance(self.manifest.get('artifacts'), dict)):
                    raise AISError('Ingest context changed; choose a new output directory')
            else:
                self.manifest = {'schema_version':'1.0.0', 'context':self.context, 'artifacts':{}}
                self._save()
            # Verify every checkpoint artifact before continuing, not just the next stage.
            for name, digest in self.manifest['artifacts'].items():
                target = self._target(name)
                if target.is_symlink() or not target.is_file() or file_hash(target) != digest:
                    raise AISError('Checkpoint artifact is missing or modified; refusing resume')
            return self
        except BaseException:
            self.lock.unlink()
            raise

    def _target(self, name):
        if not isinstance(name, str) or Path(name).name != name or name in {'.', '..', 'ingest_manifest.json', '.ingest.lock'}:
            raise AISError('Invalid ingest artifact name')
        return self.output / name

    def _save(self):
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=self.output, prefix='.manifest-', delete=False) as stream:
                temporary = Path(stream.name)
                json.dump(self.manifest, stream, ensure_ascii=False, allow_nan=False, indent=2)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.path)
            directory_fd = os.open(self.output, os.O_RDONLY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def artifact(self, name, producer):
        target = self._target(name)
        expected = self.manifest['artifacts'].get(name)
        if expected:
            if target.is_symlink() or not target.is_file() or file_hash(target) != expected:
                raise AISError('Checkpoint artifact is missing or modified; refusing resume')
            return target
        if target.exists() or target.is_symlink():
            raise AISError('Unrecorded output already exists; refusing to adopt or overwrite it')
        producer(target)
        if not target.is_file() or target.is_symlink():
            raise AISError('Stage did not publish a regular output file')
        self.manifest['artifacts'][name] = file_hash(target)
        self._save()
        return target

    def __exit__(self, *args):
        self.lock.unlink()
