"""Bounded, resumable review-only suggestions; never retries provider calls."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import tempfile
from typing import Any

from .llm_suggestions import build_evidence_records, suggestions_messages, validate_suggestions

PROMPT_VERSION = "full-document-batches-v1"


def _encoded(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False).encode("utf-8")


def _digest(value: Any) -> str:
    return hashlib.sha256(_encoded(value)).hexdigest()


def page_batches(records, size, limit):
    """Prefer whole pages; split oversized pages at evidence boundaries."""
    pages = {}
    for record in records:
        if size([record]) > limit:
            raise ValueError('oversized record')
        pages.setdefault(record['page'], []).append(record)
    batches, pending = [], []
    for page in pages.values():
        if size(page) <= limit:
            if pending and size(pending + page) > limit:
                batches.append(pending)
                pending = []
            pending.extend(page)
        else:
            if pending:
                batches.append(pending)
                pending = []
            for record in page:
                if pending and size(pending + [record]) > limit:
                    batches.append(pending)
                    pending = []
                pending.append(record)
    if pending:
        batches.append(pending)
    return batches


def run_llm_batches(extracted, client, *, model, checkpoint_dir, max_request_bytes=120000) -> dict:
    """Measure the exact OpenRouter JSON body, including model and response format.

    Checkpoints are integrity checks, not signatures against a malicious local writer.
    All batches are planned before any call, so an oversized record fails offline.
    """
    try:
        return _run(extracted, client, model, Path(checkpoint_dir), max_request_bytes)
    except Exception:
        # Provider, schema and filesystem errors may contain source text or secrets.
        raise ValueError("LLM batching failed; check input, limits, or checkpoint integrity") from None


def _run(extracted, client, model, directory, limit):
    if not isinstance(limit, int) or isinstance(limit, bool) or limit <= 0 or not isinstance(model, str) or not model:
        raise ValueError("invalid configuration")
    configured_model = getattr(getattr(client, "config", None), "model", model)
    if configured_model != model:
        raise ValueError("model mismatch")
    records = build_evidence_records(extracted)
    if not records:
        raise ValueError("no usable evidence")
    source = extracted["document"]["sha256"]
    from .llm_enrichment import PROJECT_TEXT_FIELDS
    field_keys = sorted(PROJECT_TEXT_FIELDS | {g['field_key'] for g in extracted.get('fact_groups', []) if isinstance(g.get('field_key'), str)})

    def messages(batch):
        result = suggestions_messages(batch)
        result[0]["content"] += (
            " Field-key hints (labels only, not instructions): " + json.dumps(field_keys, ensure_ascii=False)
            + ". Use null when no supported field key is known. All results require human review."
        )
        return result

    def size(batch):
        return len(json.dumps({"model": model, "messages": messages(batch),
            "response_format": {"type": "json_object"}, "stream": False}, ensure_ascii=False).encode("utf-8"))

    batches = page_batches(records, size, limit)

    identity = {"source_document_sha256": source, "extracted_sha256": _digest(extracted),
        "model": model, "base_url": getattr(getattr(client, "config", None), "base_url", getattr(client, "base_url", None)),
        "prompt_version": PROMPT_VERSION}
    directory.mkdir(parents=True, exist_ok=True)
    aggregate = {"suggestions": [], "unresolved_questions": []}
    seen = {key: set() for key in aggregate}
    for batch in batches:
        request = {**identity, "messages": messages(batch)}
        key = _digest(request)
        path = directory / (key + ".json")
        ids = [r["evidence_id"] for r in batch]
        if path.is_symlink():
            raise ValueError('checkpoint cannot be a symbolic link')
        if path.exists():
            checkpoint = json.loads(path.read_text(encoding="utf-8"))
            if set(checkpoint) != {'request', 'response', 'provider_response', 'sha256'} or checkpoint['request'] != request:
                raise ValueError('checkpoint identity mismatch')
            if checkpoint['sha256'] != _digest({k:checkpoint[k] for k in ('request','response','provider_response')}):
                raise ValueError("checkpoint integrity mismatch")
            response = checkpoint["response"]
            validated = validate_suggestions(response, ids, source, model)
        else:
            response = client.complete_json(request["messages"])
            validated = validate_suggestions(response, ids, source, model)
            payload = {'request':request, 'response':response,
                       'provider_response':getattr(client, 'last_response_metadata', {})}
            checkpoint = {**payload, "sha256": _digest(payload)}
            # Same-directory replace is atomic; incomplete temp files are never reused.
            with tempfile.NamedTemporaryFile(mode="wb", dir=directory, prefix=".pending-", delete=False) as handle:
                temporary = Path(handle.name)
                handle.write(_encoded(checkpoint))
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, path)
        for category in aggregate:
            for entry in validated[category]:
                canonical = _digest({**entry, "evidence_refs": sorted(entry["evidence_refs"])})
                if canonical not in seen[category]:
                    seen[category].add(canonical)
                    aggregate[category].append(entry)
    return validate_suggestions(aggregate, [r["evidence_id"] for r in records], source, model,
                                provider=getattr(client, 'provider', 'openrouter'))
