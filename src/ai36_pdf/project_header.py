"""Project header fields read from the design assignment.

The assignment (задание на проектирование) is the scope source: it names the
object, the line, the supply point and the voltage level. Its page carries live
text in both delivered PDFs, so these fields need no OCR.

Deliberate exclusions. The assignment also states an orientation length
('ориентировочной протяжённостью 0,045 км'). That is a planning hint, not the
scope length, so this module never reads it — the route length comes from the
working schedule and the plan, and the precedence rules own that decision
(BR006). A header extractor that also returned the assignment length would put
the weakest source into the strongest position.

Every returned entry keeps its page and method, so a reader can tell a native
text value from an OCR one without re-deriving it.
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any

_ASSIGNMENT_PAGE = re.compile(r"\bзадание\s+на\s+проектирование\b", re.IGNORECASE)

_ASSIGNMENT_TITLE = re.compile(r"договор\s*тп\s*№?\s*(?P<value>[0-9]{4}/[^\s,]+)", re.IGNORECASE)
_OBJECT_TYPE = re.compile(
    r"\(\s*до\s*35\s*кв\s*\)[\s\n]+(?P<value>[^\n]{3,70})", re.IGNORECASE)
_LINE_NAME = re.compile(
    r"^\s*(?P<value>ВЛ[\s\-–—]?0,4\s*кВ\s+Л\.\s*\d\s*\n?\s*КТП[\s\-–—]?\s*\d+)\s*$",
    re.IGNORECASE | re.MULTILINE)
_SUPPLY_POINT = re.compile(
    r"(?P<value>ПС\s*\d+\s+[А-Яа-яЁё\-]+(?:\s+[А-Яа-яЁё\-]+)?"
    r"(?:\s+ВЛ\s*\d+\s*кВ\s*№?\s*\d+)?)", re.UNICODE)
_VOLTAGE = re.compile(r"уровень\s+напряжения\s*[:\s]*(?P<value>\d+[.,]?\d*)\s*кв", re.IGNORECASE)
_SUPPLY_CHAIN = re.compile(
    r"\b(?P<value>ПС\s*\d+(?:(?!\n\s*\d+\.\s*\n).){1,220}?"
    r"\s+к\s+проектируемой\s+опоре\s+ВЛ\s*\d+(?:[.,]\d+)?\s*"
    r"кВ\s+Л\.\s*\d+\s+КТП\s*[-–—]?\s*\d+)"
    r"(?=\s*(?:\n\s*\d+\.|$))", re.IGNORECASE | re.DOTALL)
_WORK_KIND = re.compile(
    r"вид\s+работ\s*[:\s]*\n\s*(?P<value>[^\n]{3,60})", re.IGNORECASE)
_RELIABILITY = re.compile(
    r"категория\s+надежности\s+электроснабжения\s*[:\s]*(?P<value>[IVX]+)", re.IGNORECASE)

# Text that follows a label on the next line but is not a value: a list marker,
# a section sign or a dash carries no header meaning. A bare number is NOT in
# this set: '0.38' and '15.0' are exactly the readings we are after, and the
# contract number '2026/ПрЭС/26253/Т88' opens with digits too.
_NOT_A_VALUE = re.compile(r"^\s*(?:\d+\.\s*$|§|-|—|–|\)|\.$)")


def _normalize_decimal(value: str) -> str | None:
    """Fold a written decimal to a plain dot form, keeping no trailing zeros."""
    try:
        number = Decimal(value.replace(",", "."))
    except (InvalidOperation, ValueError):
        return None
    if not number.is_finite():
        return None
    return format(number.normalize(), "f")


def _clean(value: str) -> str:
    return " ".join(str(value).split()).strip(" ;,")


def _plausible(value: str) -> bool:
    return bool(value) and not _NOT_A_VALUE.match(value)


def extract_project_header_readings(pages: list[dict[str, Any]]) -> list[tuple[str, dict[str, Any]]]:
    """Keep every native reading; only an assignment heading grants that source role."""
    readings: list[tuple[str, dict[str, Any]]] = []
    for page in sorted(pages, key=lambda item: int(item["page"])):
        text = str(page.get("text", ""))
        source_role = "assignment" if _ASSIGNMENT_PAGE.search(text) else "document_text"
        for key, pattern in (
            ("project.title", _ASSIGNMENT_TITLE),
            ("project.object_type", _OBJECT_TYPE),
            ("project.line_name", _LINE_NAME),
            ("project.supply_point", _SUPPLY_POINT),
            ("project.supply_chain", _SUPPLY_CHAIN),
            ("project.voltage_level_kv", _VOLTAGE),
            ("project.work_kind", _WORK_KIND),
            ("project.reliability_category", _RELIABILITY),
        ):
            for match in pattern.finditer(text):
                value = _clean(match.group("value"))
                if not _plausible(value):
                    continue
                entry: dict[str, Any] = {
                    "value": value,
                    "raw_value": match.group("value"),
                    "page": int(page["page"]),
                    "method": "direct_text",
                    "engine": page.get("engine") or "PyMuPDF",
                    "source_role": source_role,
                }
                if key == "project.voltage_level_kv":
                    normalized = _normalize_decimal(value)
                    if normalized is None:
                        continue
                    entry["value"] = normalized
                    entry["unit"] = "kV"
                readings.append((key, entry))
    return readings


def extract_project_header(pages: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Single-value view for header previews; resolution uses all readings instead."""
    header: dict[str, dict[str, Any]] = {}
    readings = extract_project_header_readings(pages)
    for key, entry in sorted(readings, key=lambda item: item[1]["source_role"] != "assignment"):
        header.setdefault(key, entry)
    return header