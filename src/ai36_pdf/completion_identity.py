"""Completion-only resume identity; independent LLM checkpoints are untouched."""

from __future__ import annotations

import hashlib
import json
import platform
from importlib import metadata
from pathlib import Path
from typing import Any, Callable


def _json_hash(payload: Any) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(',', ':'),
                         ensure_ascii=False, allow_nan=False).encode('utf-8')
    return hashlib.sha256(encoded).hexdigest()


def completion_identity(
    *,
    code_root: str | Path | None = None,
    schema_root: str | Path | None = None,
    policy_loader: Callable[[], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Fingerprint effective policy, package Python, schemas and runtime.

    Optional roots/loaders isolate tests; production callers supply no arguments.
    Paths are deliberately absent from the result. Nothing is cached: policy or
    code edits must reject completion resume even within the same process.
    """
    from .decision_rules import load_customer_decisions, load_supplemental_policy
    from . import validation

    root = Path(code_root) if code_root is not None else Path(__file__).resolve().parent
    code = {
        path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(root.rglob('*.py'))
        if not any(part.startswith('.') or part in {'__pycache__', 'worktrees'}
                   for part in path.relative_to(root).parts)
    }
    if schema_root is None:
        schemas = {f'{kind}.schema.json': _json_hash(validation._load_schema(kind))
                   for kind in validation.KINDS}
        if code_root is None:
            discovery_schema=Path(__file__).resolve().parents[2]/'schemas'/'object_discovery.schema.json'
            if discovery_schema.is_file():
                schemas['object_discovery.schema.json']=_json_hash(json.loads(discovery_schema.read_text('utf-8')))
    else:
        schemas = {path.relative_to(schema_root).as_posix(): _json_hash(
            json.loads(path.read_text(encoding='utf-8')))
            for path in sorted(Path(schema_root).rglob('*.schema.json'))}
    dependencies = {}
    for name in ('ai36-pdf', 'jsonschema', 'referencing', 'PyMuPDF', 'openpyxl',
                 'paddleocr', 'paddlepaddle', 'psutil', 'Pillow',
                 'opencv-python-headless', 'python-dotenv', 'psycopg'):
        try:
            dependencies[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            dependencies[name] = None
    return {
        'version': 1,
        'customer_decisions_sha256': _json_hash(
            (load_customer_decisions if policy_loader is None else policy_loader)()),
        'supplemental_policy_sha256': {name: _json_hash(load_supplemental_policy(name))
            for name in ('execution_approvals.v1.json', 'visual_corrections.v1.json', 'example_materials.v1.json', 'coordinate_bindings.v1.json')},
        'code': code,
        'schemas': schemas,
        'runtime': {'python': platform.python_version(),
                    'implementation': platform.python_implementation(),
                    'dependencies': dependencies},
    }
