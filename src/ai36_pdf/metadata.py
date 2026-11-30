"""Local, hash-scoped metadata sidecar loading; no service connector."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Mapping

from .validation import require_valid


def _reject_constant(value: str) -> None:
    raise ValueError(f"non-finite JSON number: {value}")


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def coordinate_metadata_authorizes_geometry(coordinates: Mapping[str, Any]) -> bool:
    crs, zone = coordinates.get("crs"), coordinates.get("zone")
    return coordinates.get("axis_order") == "XY" and (
        (crs == "WGS-84" and zone is None)
        or (crs == "МСК-16" and isinstance(zone, str) and bool(zone.strip()))
    )


def load_project_metadata(
    path: str | Path,
    *,
    expected_document_sha256: str,
) -> dict[str, Any]:
    """Load a local AIS-KS sidecar tied to exactly one extracted PDF.

    The sidecar hash is computed from its original bytes and retained in the
    returned object. No network, database, alias, or date fallback is used.
    """
    source = Path(path).expanduser().resolve()
    raw = source.read_bytes()
    payload = json.loads(
        raw.decode("utf-8"),
        parse_constant=_reject_constant,
        object_pairs_hook=_reject_duplicate_keys,
    )
    require_valid("project_metadata", payload)
    if payload["source_document_sha256"] != expected_document_sha256:
        raise ValueError("project metadata source_document_sha256 does not match extracted PDF")

    metadata_sha256 = hashlib.sha256(raw).hexdigest()
    supplied_hash = payload.get("source_metadata_sha256")
    if supplied_hash is not None and supplied_hash != metadata_sha256:
        raise ValueError("project metadata source_metadata_sha256 does not match sidecar bytes")
    return {**payload, "source_metadata_sha256": metadata_sha256}
