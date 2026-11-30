"""Exact-match reference catalogs (НСИ) supplied as read-only workbooks.

A catalog only ever resolves a value that is present in the delivered file.
Free text, abbreviations, and fuzzy variants stay unresolved on purpose: the
object type drives engineering scope, so a wrong guess is worse than a blank.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_TYPE_HEADERS = {
    "Наименование": "name",
    "Краткое наименование": "short_name",
    "Вид объекта": "object_view",
    "С установкой КТП": "ktp_installed",
    "Тип ИП": "investment_type",
    "Признак актуальности": "is_current",
}
_DASHES = "\u2010\u2011\u2012\u2013\u2014\u2015\u2212"
_SPACE = re.compile(r"\s+")
_ACTUAL_NO = re.compile(r"^нет$", re.IGNORECASE)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def normalize_catalog_name(value: Any) -> str:
    """Fold case, dash and spacing variants without inventing characters."""
    if value is None:
        return ""
    text = unicodedata.normalize("NFKC", str(value))
    text = "".join("-" if char in _DASHES else char for char in text)
    text = _SPACE.sub(" ", text.replace("\u00a0", " ")).strip()
    return text


@dataclass(frozen=True)
class ObjectTypeEntry:
    name: str
    short_name: str | None
    object_view: str | None
    ktp_installed: str | None
    investment_type: str | None
    is_current: str | None

    @property
    def is_actual(self) -> bool:
        """Whether the reference marks the entry as current."""
        return self.is_current is not None and _ACTUAL_NO.match(self.is_current.strip()) is None


@dataclass(frozen=True)
class ObjectTypeMatch:
    status: str
    entry: ObjectTypeEntry | None
    query: str
    candidates: tuple[ObjectTypeEntry, ...] = ()


class ObjectTypeCatalog:
    """Hash-registered, exact-match object-type lookup."""

    def __init__(self, entries: Sequence[ObjectTypeEntry], *, sha256: str, path: str):
        self._entries = tuple(entries)
        self.sha256 = sha256
        self.path = path
        index: dict[str, list[ObjectTypeEntry]] = {}
        for entry in self._entries:
            index.setdefault(normalize_catalog_name(entry.name).casefold(), []).append(entry)
        self._index = index

    def __len__(self) -> int:
        return len(self._entries)

    def __iter__(self) -> Iterator[ObjectTypeEntry]:
        return iter(self._entries)

    def match(self, value: Any) -> ObjectTypeMatch:
        query = normalize_catalog_name(value)
        if not query:
            return ObjectTypeMatch("not_found", None, query)
        hits = self._index.get(query.casefold(), ())
        if not hits:
            return ObjectTypeMatch("not_found", None, query)
        if len(hits) > 1:
            return ObjectTypeMatch("ambiguous", None, query, tuple(hits))
        return ObjectTypeMatch("exact", hits[0], query, tuple(hits))


class VoltageGroupCatalog:
    """Controlled list of voltage-group names, with no derived kV mapping."""

    def __init__(self, names: Sequence[str], *, sha256: str, path: str):
        self._names = tuple(names)
        self.sha256 = sha256
        self.path = path
        self._folded = {name.casefold(): name for name in self._names}

    def __len__(self) -> int:
        return len(self._names)

    def __iter__(self) -> Iterator[str]:
        return iter(self._names)

    @property
    def names(self) -> tuple[str, ...]:
        return self._names

    def contains(self, value: Any) -> bool:
        return normalize_catalog_name(value).casefold() in self._folded


def _sheet_rows(sheet: Any) -> list[list[Any]]:
    rows: list[list[Any]] = []
    for values in sheet.iter_rows(values_only=True):
        if any(value is not None and str(value).strip() for value in values):
            rows.append(list(values))
    return rows


def _resolve_path(path: Any, kind: str) -> Path:
    if not isinstance(path, (str, Path)):
        raise ValueError(f"{kind} catalog path must be a path")
    resolved = Path(path).expanduser().resolve()
    if not resolved.is_file():
        raise FileNotFoundError(resolved)
    return resolved


def _open_workbook(path: Path) -> Any:
    from openpyxl import load_workbook

    # Deliberately not read_only: a delivered workbook may declare a wrong
    # <dimension> (the reference 'Группа напряжений' file says A1:C1 while
    # holding 20 rows) and streaming readers would silently return one row.
    workbook = load_workbook(path, data_only=True, read_only=False)
    if not workbook.sheetnames:
        workbook.close()
        raise ValueError("catalog workbook has no sheets")
    return workbook


def load_object_types(path: Any) -> ObjectTypeCatalog:
    """Load the object-type НСИ exactly as delivered."""
    source = _resolve_path(path, "object-type")
    workbook = _open_workbook(source)
    try:
        rows = _sheet_rows(workbook[workbook.sheetnames[0]])
    finally:
        workbook.close()
    if not rows:
        return ObjectTypeCatalog((), sha256=_sha256(source), path=str(source))
    header = [normalize_catalog_name(cell) for cell in rows[0]]
    missing = [name for name in _TYPE_HEADERS if name not in header]
    if missing:
        raise ValueError(f"object-type catalog is missing columns: {missing}")
    positions = {field: header.index(name) for name, field in _TYPE_HEADERS.items()}

    entries: list[ObjectTypeEntry] = []
    for row in rows[1:]:
        def cell(field: str) -> str | None:
            index = positions[field]
            if index >= len(row) or row[index] is None:
                return None
            text = normalize_catalog_name(row[index])
            return text or None

        name = cell("name")
        if name is None:
            continue
        entries.append(ObjectTypeEntry(
            name=name,
            short_name=cell("short_name"),
            object_view=cell("object_view"),
            ktp_installed=cell("ktp_installed"),
            investment_type=cell("investment_type"),
            is_current=cell("is_current"),
        ))
    return ObjectTypeCatalog(entries, sha256=_sha256(source), path=str(source))


def load_voltage_groups(path: Any) -> VoltageGroupCatalog:
    """Load the voltage-group name list exactly as delivered."""
    source = _resolve_path(path, "voltage-group")
    workbook = _open_workbook(source)
    try:
        rows = _sheet_rows(workbook[workbook.sheetnames[0]])
    finally:
        workbook.close()
    if not rows:
        raise ValueError("voltage-group catalog is empty")
    seen: dict[str, str] = {}
    for row in rows[1:]:
        value = normalize_catalog_name(row[0] if row else None)
        if value and value.casefold() not in seen:
            seen[value.casefold()] = value
    names = tuple(sorted(seen.values(), key=lambda item: item.casefold()))
    if not names:
        raise ValueError("voltage-group catalog has no usable names")
    return VoltageGroupCatalog(names, sha256=_sha256(source), path=str(source))


@dataclass(frozen=True)
class ObjectScope:
    """Catalog-confirmed scope attributes, with every gap kept explicit."""

    status: str
    raw_value: str
    object_type: str | None
    object_view: str | None
    object_short_name: str | None
    ktp_installed: str | None
    investment_type: str | None
    voltage_group: str | None
    object_type_catalog_sha256: str | None
    voltage_group_catalog_sha256: str | None
    issues: tuple[dict[str, Any], ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "raw_value": self.raw_value,
            "object_type": self.object_type,
            "object_view": self.object_view,
            "object_short_name": self.object_short_name,
            "ktp_installed": self.ktp_installed,
            "investment_type": self.investment_type,
            "voltage_group": self.voltage_group,
            "object_type_catalog_sha256": self.object_type_catalog_sha256,
            "voltage_group_catalog_sha256": self.voltage_group_catalog_sha256,
            "issues": [dict(issue) for issue in self.issues],
        }


def _issue(code: str, message: str) -> dict[str, Any]:
    return {"code": code, "severity": "warning", "status": "open", "message": message}


def classify_object_scope(
    raw_value: Any,
    object_type_catalog_path: Any,
    voltage_group_catalog_path: Any = None,
    *,
    voltage_group: Any = None,
) -> ObjectScope:
    """Resolve object type/view and, separately, an optional voltage group.

    Only a catalog row present verbatim (after case/dash/spacing folding)
    becomes a confirmed attribute. Everything else keeps the raw text and is
    reported for review; no abbreviation or fuzzy match is promoted. The two
    fields are independent: an object type is never tested as a voltage group.
    """
    raw = normalize_catalog_name(raw_value)
    issues: list[dict[str, Any]] = []
    if not raw:
        issues.append(_issue("OBJECT_TYPE_EMPTY", "No object type text was supplied"))

    types = load_object_types(object_type_catalog_path)
    entry: ObjectTypeEntry | None = None
    if raw:
        match = types.match(raw)
        if match.status == "exact" and match.entry is not None:
            entry = match.entry
        elif match.status == "ambiguous":
            issues.append(_issue("OBJECT_TYPE_AMBIGUOUS",
                                 "Object type matches several catalog rows"))
        else:
            issues.append(_issue("OBJECT_TYPE_NOT_IN_CATALOG",
                                 "Object type is absent from the catalog and stays review_required"))

    groups: VoltageGroupCatalog | None = None
    group_query = normalize_catalog_name(voltage_group)
    confirmed_group: str | None = None
    if group_query:
        if voltage_group_catalog_path is None:
            issues.append(_issue("VOLTAGE_GROUP_CATALOG_MISSING",
                                 "A voltage group was supplied without a catalog"))
        else:
            groups = load_voltage_groups(voltage_group_catalog_path)
            if groups.contains(group_query):
                confirmed_group = group_query
            else:
                issues.append(_issue("VOLTAGE_GROUP_NOT_IN_CATALOG",
                                     "Value is not a voltage-group name in the catalog"))
    elif voltage_group_catalog_path is not None:
        groups = load_voltage_groups(voltage_group_catalog_path)

    return ObjectScope(
        status="confirmed" if entry is not None else "review_required",
        raw_value=raw,
        object_type=raw or None,
        object_view=entry.object_view if entry else None,
        object_short_name=entry.short_name if entry else None,
        ktp_installed=entry.ktp_installed if entry else None,
        investment_type=entry.investment_type if entry else None,
        voltage_group=confirmed_group,
        object_type_catalog_sha256=types.sha256,
        voltage_group_catalog_sha256=groups.sha256 if groups else None,
        issues=tuple(issues),
    )
