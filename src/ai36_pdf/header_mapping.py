"""Build candidate bindings for project-header facts.

A header match proposes a target only; the shared mapper remains the authority
that decides whether a field is approved and safe to write.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping, Sequence

# Field key -> candidate header path. The shared mapper separately enforces
# which field/value semantics are approved for actual Excel writes.
_FIELD_HEADER_PATHS: dict[str, str] = {
    "project.title": "Наименование проекта",
    "project.supply_point": "Характеристики существующего объекта / Центр питания",
    "project.voltage_level_kv": "Характеристики существующего объекта / Уровень напряжения, кВ",
}


def _normalize(value: str) -> str:
    return " ".join(str(value).replace(" ", " ").split()).casefold()


def _default_profile() -> Mapping[str, Any]:
    """Load the committed template profile so callers need not pass one."""
    path = (Path(__file__).resolve().parents[2]
            / "artifacts/templates/canonical_template_profile.v5.json")
    if not path.is_file():
        return {}
    return json.loads(path.read_text("utf-8"))


def _column_for(sheet_profile: Mapping[str, Any], header_path: str) -> str | None:
    """Return a column only when the semantic header match is unique."""
    paths = sheet_profile.get("header_paths") or {}
    wanted = _normalize(header_path)
    matches = {
        str(cell).rstrip("0123456789")
        for cell, path in paths.items()
        if _normalize(path) == wanted or wanted in _normalize(path)
    }
    return next(iter(matches)) if len(matches) == 1 else None


def build_header_bindings(
    header: Mapping[str, Mapping[str, Any]],
    *,
    sheet: str,
    row: int,
    profile: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Return candidate bindings for known project-header fields on ``sheet``."""
    sheets = (profile if profile is not None else _default_profile()).get("sheets", {})
    sheet_profile = sheets.get(sheet)
    if not isinstance(sheet_profile, Mapping):
        return []
    allowed = set(sheet_profile.get("allowed_write_cells") or ())
    bindings: list[dict[str, Any]] = []
    taken: set[str] = set()

    for field_key, header_path in _FIELD_HEADER_PATHS.items():
        entry = header.get(field_key)
        if not entry or not str(entry.get("value", "")).strip():
            continue
        column = _column_for(sheet_profile, header_path)
        if column is None:
            continue
        coordinate = f"{column}{row}"
        if coordinate in taken or (allowed and coordinate not in allowed):
            continue
        taken.add(coordinate)
        bindings.append({
            "fact_id": field_key,
            "field_key": field_key,
            "sheet": sheet,
            "cell": coordinate,
            "row": row,
            "row_role": "line_header",
            "semantic_header_path": header_path,
        })
    return bindings


def build_structured_header_bindings(
    facts: Sequence[Mapping[str, Any]],
    *,
    project_entity_id: str,
    sheet: str,
    row: int,
    profile: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Bind resolved project facts to the requested sheet's exact header path.

    This function creates bindings only. The shared fact mapper remains the
    sole authority that can create writes after status, evidence, entity,
    target-cell, and template checks pass.
    """
    sheets = (profile if profile is not None else _default_profile()).get("sheets", {})
    sheet_profile = sheets.get(sheet)
    if not isinstance(sheet_profile, Mapping):
        return []
    allowed = set(sheet_profile.get("allowed_write_cells") or ())
    bindings: list[dict[str, Any]] = []
    taken: set[str] = set()

    for fact in facts:
        field_key = fact.get("field_key")
        if field_key not in _FIELD_HEADER_PATHS:
            continue
        if fact.get("entity_id") != project_entity_id:
            continue
        if fact.get("status") not in {"present", "derived"} or fact.get("normalized_value") is None:
            continue
        fact_id = fact.get("fact_id")
        if not isinstance(fact_id, str) or not fact_id:
            continue
        header_path = _FIELD_HEADER_PATHS[str(field_key)]
        column = _column_for(sheet_profile, header_path)
        if column is None:
            continue
        coordinate = f"{column}{row}"
        if coordinate not in allowed:
            continue
        if coordinate in taken:
            raise ValueError(f"multiple project facts resolve to the same header cell: {coordinate}")
        taken.add(coordinate)
        bindings.append({
            "fact_id": fact_id,
            "entity_id": project_entity_id,
            "field_key": str(field_key),
            "sheet": sheet,
            "cell": coordinate,
            "row": row,
            "row_role": "project_header",
            "semantic_header_path": header_path,
        })
    return bindings