"""Serializable contracts for the local PDF-to-Excel pipeline."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Sequence


@dataclass(frozen=True)
class Provenance:
    """Evidence for one extracted value.

    The document hash is deliberately kept on each provenance record so a
    candidate remains auditable when it is copied out of a run manifest.
    """

    document_sha256: str
    page: int | None
    bbox_px: tuple[float, float, float, float] | None
    method: str
    engine: str | None
    config: Mapping[str, Any]
    render_dpi: int | None
    sheet: str | None = None
    cell: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "document_sha256": self.document_sha256,
            "page": self.page,
            "bbox_px": list(self.bbox_px) if self.bbox_px is not None else None,
            "method": self.method,
            "engine": self.engine,
            "config": dict(self.config),
            "render_dpi": self.render_dpi,
            "sheet": self.sheet,
            "cell": self.cell,
        }


@dataclass(frozen=True)
class Candidate:
    """Raw and normalized representations of one possible fact value."""

    raw_value: Any
    normalized_value: Any
    unit: str | None
    semantic_type: str
    source_role: str
    provenance: tuple[Provenance, ...]
    ocr_confidence: float | None
    context_confidence: float | None
    validations: tuple[dict[str, Any], ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "raw_value": self.raw_value,
            "normalized_value": self.normalized_value,
            "unit": self.unit,
            "semantic_type": self.semantic_type,
            "source_role": self.source_role,
            "provenance": [item.to_dict() for item in self.provenance],
            "validations": [dict(item) for item in self.validations],
            "confidence": {
                "ocr": self.ocr_confidence,
                "context": self.context_confidence,
            },
        }


@dataclass(frozen=True)
class FactGroup:
    """All candidates for one semantic field and entity hint."""

    field_key: str
    entity_hint: str | None
    candidates: tuple[Candidate, ...]
    resolution_status: str
    rule_id: str | None = None
    searched_source_ids: tuple[str, ...] = ()
    selected_candidate_index: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "field_key": self.field_key,
            "entity_hint": self.entity_hint,
            "candidates": [item.to_dict() for item in self.candidates],
            "resolution": {
                "status": self.resolution_status,
                "rule_id": self.rule_id,
                "searched_source_ids": list(self.searched_source_ids),
                "selected_candidate_index": self.selected_candidate_index,
            },
        }


def build_extracted_document(
    *,
    path: str,
    sha256: str,
    page_count: int,
    pages: Sequence[Mapping[str, Any]] = (),
    fact_groups: Sequence[FactGroup] = (),
    review_issues: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """Build the stable Stage-A JSON envelope.

    Extraction adapters can add page-level details without changing the fact
    contract. The function returns plain JSON-compatible values on purpose.
    """

    return {
        "schema_version": "1.0",
        "document": {
            "path": path,
            "sha256": sha256,
            "page_count": page_count,
        },
        "pages": [dict(page) for page in pages],
        "fact_groups": [group.to_dict() for group in fact_groups],
        "review_issues": [dict(issue) for issue in review_issues],
    }


def validate_extracted_document(document: Mapping[str, Any]) -> list[str]:
    """Return deterministic contract errors without external dependencies."""

    errors: list[str] = []
    if document.get("schema_version") != "1.0":
        errors.append("schema_version must be 1.0")

    metadata = document.get("document")
    if not isinstance(metadata, Mapping):
        errors.append("document must be an object")
    else:
        digest = metadata.get("sha256")
        if not isinstance(digest, str) or len(digest) != 64 or any(
            char not in "0123456789abcdef" for char in digest
        ):
            errors.append("document.sha256 must be a lowercase SHA-256 digest")
        page_count = metadata.get("page_count")
        if not isinstance(page_count, int) or isinstance(page_count, bool) or page_count < 1:
            errors.append("document.page_count must be a positive integer")

    groups = document.get("fact_groups")
    if not isinstance(groups, list):
        errors.append("fact_groups must be an array")
        return errors

    for group_index, group in enumerate(groups):
        prefix = f"fact_groups[{group_index}]"
        if not isinstance(group, Mapping):
            errors.append(f"{prefix} must be an object")
            continue
        resolution = group.get("resolution")
        if not isinstance(resolution, Mapping):
            errors.append(f"{prefix}.resolution must be an object")
            resolution = {}
        status = resolution.get("status")
        candidates = group.get("candidates")
        if not isinstance(candidates, list):
            errors.append(f"{prefix}.candidates must be an array")
            candidates = []
        if status == "not_found" and not resolution.get("searched_source_ids"):
            errors.append(
                f"{prefix}.resolution.searched_source_ids is required for not_found"
            )
        if status == "conflict" and len(candidates) < 2:
            errors.append(
                f"{prefix}.candidates must contain at least two items for conflict"
            )

        for candidate_index, candidate in enumerate(candidates):
            candidate_prefix = f"{prefix}.candidates[{candidate_index}]"
            if not isinstance(candidate, Mapping):
                errors.append(f"{candidate_prefix} must be an object")
                continue
            if "raw_value" not in candidate or "normalized_value" not in candidate:
                errors.append(f"{candidate_prefix} must keep raw_value and normalized_value")
            provenance = candidate.get("provenance")
            if not isinstance(provenance, list) or not provenance:
                errors.append(f"{candidate_prefix}.provenance must not be empty")
            else:
                for evidence_index, evidence in enumerate(provenance):
                    evidence_prefix = f"{candidate_prefix}.provenance[{evidence_index}]"
                    if not isinstance(evidence, Mapping):
                        errors.append(f"{evidence_prefix} must be an object")
                        continue
                    for key in (
                        "document_sha256",
                        "page",
                        "bbox_px",
                        "method",
                        "engine",
                        "config",
                        "render_dpi",
                    ):
                        if key not in evidence:
                            errors.append(f"{evidence_prefix}.{key} is required")
            confidence = candidate.get("confidence")
            if not isinstance(confidence, Mapping):
                errors.append(f"{candidate_prefix}.confidence must be an object")
            else:
                for key in ("ocr", "context"):
                    value = confidence.get(key)
                    if value is not None and (
                        not isinstance(value, (int, float))
                        or isinstance(value, bool)
                        or not 0 <= value <= 1
                    ):
                        errors.append(
                            f"{candidate_prefix}.{key}_confidence must be between 0 and 1"
                        )
    return errors
