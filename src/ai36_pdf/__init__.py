"""AI-36-PDF local extraction and export package."""

from .contracts import (
    Candidate,
    FactGroup,
    Provenance,
    build_extracted_document,
    validate_extracted_document,
)

__all__ = [
    "Candidate",
    "FactGroup",
    "Provenance",
    "build_extracted_document",
    "validate_extracted_document",
]
