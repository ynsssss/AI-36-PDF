"""Wire-mark normalization used by the dedicated-feeder route reader.

Extracted verbatim from the original ``rules.normalize_wire_mark``. The rest of
that module (facts, precedence) belongs to the old fact pipeline and is not part
of the rebuilt app.
"""
from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class WireMark:
    raw_value: str
    normalized_mark: str
    phase_conductor_count: int | None
    core_count: int | None
    explicit_grouped_single_conductors: bool


_SIP_PREFIX_RE = re.compile(r"^сип\s*-?\s*(?P<family>\d+)", re.IGNORECASE)
_GROUPED_RE = re.compile(
    r"^СИП-(?P<family>\d+)\s+(?P<count>\d+)x\(\s*1x\s*(?P<section>[\d.,]+)\s*\)$",
    re.IGNORECASE,
)
_MULTICORE_RE = re.compile(
    r"^СИП-(?P<family>\d+)\s+(?P<count>\d+)x\s*(?P<section>[\d.,]+)$",
    re.IGNORECASE,
)


def _normalized_sip_text(raw_value: str) -> str:
    value = raw_value.replace("\u00a0", " ").strip()
    value = re.sub(r"[×хХxX*]", "x", value)
    value = re.sub(r"\s+", " ", value)
    prefix = _SIP_PREFIX_RE.match(value)
    if prefix:
        value = f"СИП-{prefix.group('family')}" + value[prefix.end():]
    return value


def _section_text(value: str) -> str:
    return value.replace(",", ".")


def normalize_wire_mark(raw_value: str) -> WireMark:
    """Normalize separators while distinguishing grouped phases from SIP-4 cores."""

    normalized_input = _normalized_sip_text(raw_value)
    grouped = _GROUPED_RE.match(normalized_input)
    if grouped:
        family = grouped.group("family")
        section = _section_text(grouped.group("section"))
        return WireMark(
            raw_value=raw_value,
            normalized_mark=f"СИП-{family} 1х{section}",
            phase_conductor_count=int(grouped.group("count")),
            core_count=1,
            explicit_grouped_single_conductors=True,
        )

    multicore = _MULTICORE_RE.match(normalized_input)
    if multicore:
        family = multicore.group("family")
        count = int(multicore.group("count"))
        section = _section_text(multicore.group("section"))
        return WireMark(
            raw_value=raw_value,
            normalized_mark=f"СИП-{family} {count}х{section}",
            phase_conductor_count=None,
            core_count=count,
            explicit_grouped_single_conductors=False,
        )

    return WireMark(
        raw_value=raw_value,
        normalized_mark=normalized_input.replace("x", "х"),
        phase_conductor_count=None,
        core_count=None,
        explicit_grouped_single_conductors=False,
    )
