"""Deterministic normalization and source-priority rules."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable

from .contracts import Candidate, FactGroup


@dataclass(frozen=True)
class Quantity:
    raw_value: str
    value: Decimal
    unit: str
    source_unit: str


@dataclass(frozen=True)
class WireMark:
    raw_value: str
    normalized_mark: str
    phase_conductor_count: int | None
    core_count: int | None
    explicit_grouped_single_conductors: bool


@dataclass(frozen=True)
class WireLengthDerivation:
    derivation_id: str
    formula_id: str
    formula_version: str
    expression: str
    inputs: dict[str, Any]
    output_value: Decimal
    output_unit: str
    rounding: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "derivation_id": self.derivation_id,
            "formula_id": self.formula_id,
            "formula_version": self.formula_version,
            "expression": self.expression,
            "inputs": {
                key: str(value) if isinstance(value, Decimal) else value
                for key, value in self.inputs.items()
            },
            "output_value": str(self.output_value),
            "output_unit": self.output_unit,
            "rounding": self.rounding,
        }


_LENGTH_RE = re.compile(r"(?P<number>\d+(?:[.,]\d+)?)\s*(?P<unit>км|km|м|m)\b", re.IGNORECASE)
_SIP_PREFIX_RE = re.compile(r"^сип\s*-?\s*(?P<family>\d+)", re.IGNORECASE)
_GROUPED_RE = re.compile(
    r"^СИП-(?P<family>\d+)\s+(?P<count>\d+)x\(\s*1x\s*(?P<section>[\d.,]+)\s*\)$",
    re.IGNORECASE,
)
_MULTICORE_RE = re.compile(
    r"^СИП-(?P<family>\d+)\s+(?P<count>\d+)x\s*(?P<section>[\d.,]+)$",
    re.IGNORECASE,
)


SOURCE_ROLE_PRIORITY: dict[str, int] = {
    # Rank 1 is the most authoritative source.
    "working_schedule": 1,
    "tep": 1,
    "working_plan": 2,
    "plan_callout": 2,
    "specification": 3,
    "assignment": 4,
}


def _decimal(value: Any) -> Decimal:
    try:
        return Decimal(str(value).replace(" ", "").replace("\u00a0", "").replace(",", "."))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"not a decimal quantity: {value!r}") from exc


def normalize_length(value: str | int | float | Decimal, unit: str | None = None) -> Quantity:
    """Normalize metres/kilometres to exact decimal kilometres."""

    raw_value = str(value)
    if isinstance(value, str):
        match = _LENGTH_RE.search(value.replace("\u00a0", " "))
        if match:
            number = _decimal(match.group("number"))
            source_unit = match.group("unit").casefold()
        else:
            if unit is None:
                raise ValueError(f"length must include m or km unit: {value!r}")
            number = _decimal(value)
            source_unit = unit.casefold()
    else:
        if unit is None:
            raise ValueError("unit is required for a numeric length")
        number = _decimal(value)
        source_unit = unit.casefold()

    if source_unit in {"м", "m"}:
        normalized = number / Decimal("1000")
    elif source_unit in {"км", "km"}:
        normalized = number
    else:
        raise ValueError(f"unsupported length unit: {source_unit!r}")
    return Quantity(
        raw_value=raw_value,
        value=normalized,
        unit="km",
        source_unit=source_unit,
    )


def _normalized_sip_text(raw_value: str) -> str:
    value = raw_value.replace("\u00a0", " ").strip()
    value = re.sub(r"[×хХxX*]", "x", value)
    value = re.sub(r"\s+", " ", value)
    prefix = _SIP_PREFIX_RE.match(value)
    if prefix:
        value = f"СИП-{prefix.group('family')}" + value[prefix.end() :]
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


def _candidate_key(candidate: Candidate) -> str:
    """Compare readings by value, not by how the number was written.

    Lengths normalize to Decimal, which keeps significant zeros: '0.040 км'
    and 'L=40м' are the same 40 metres but stringify to '0.040' and '0.04'.
    Keying on the numeric value lets a prose reading corroborate a plan
    callout instead of looking like a second, disagreeing opinion.
    """
    value = candidate.normalized_value
    if isinstance(value, str):
        try:
            value = _decimal(value)
        except ValueError:
            value = candidate.normalized_value
    if isinstance(value, Decimal):
        value = format(value.normalize(), "f")
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def resolve_fact_group(
    *,
    field_key: str,
    entity_hint: str | None,
    candidates: Iterable[Candidate],
    searched_source_ids: Iterable[str] = (),
    rule_id: str = "source_precedence.v1",
    geometry_authorized: bool = False,
) -> FactGroup:
    """Apply field-specific precedence without discarding losing evidence."""

    candidate_tuple = tuple(candidates)
    searched = tuple(searched_source_ids)
    if not candidate_tuple:
        return FactGroup(
            field_key=field_key,
            entity_hint=entity_hint,
            candidates=(),
            resolution_status="not_found",
            rule_id=rule_id,
            searched_source_ids=searched,
        )

    ranked = [
        (SOURCE_ROLE_PRIORITY.get(candidate.source_role, 100), index, candidate)
        for index, candidate in enumerate(candidate_tuple)
    ]
    best_rank = min(item[0] for item in ranked)
    best = [item for item in ranked if item[0] == best_rank]
    distinct_values = {_candidate_key(item[2]) for item in best}
    if len(distinct_values) > 1:
        return FactGroup(
            field_key=field_key,
            entity_hint=entity_hint,
            candidates=candidate_tuple,
            resolution_status="conflict",
            rule_id=rule_id,
            searched_source_ids=searched,
        )

    winner = best[0][2]
    # A matching assignment reading is independent corroboration for the
    # higher-priority ТЭХ value. A disagreement is still excluded because it
    # does not match the winning value and cannot resolve a conflict by itself.
    matching = [candidate for candidate in candidate_tuple
                if _candidate_key(candidate) == _candidate_key(winner)]
    evidence = [item for candidate in matching for item in candidate.provenance]
    independent_pages = {(item.document_sha256, item.page) for item in evidence if item.page is not None}
    independent_engines = {item.engine for item in evidence if item.engine}
    has_native = any(item.method == "direct_text" for item in winner.provenance)
    # Domain decisions remain blocked even when two extractors agree on text.
    blocked = ((field_key.startswith("geometry.") and not geometry_authorized)
               or field_key.startswith("component.")
               or field_key in {"length.unitless", "support.operational_id", "commissioning.date"})
    reviewed = not blocked and (has_native or len(independent_pages) >= 2 or len(independent_engines) >= 2)
    return FactGroup(
        field_key=field_key,
        entity_hint=entity_hint,
        candidates=candidate_tuple,
        resolution_status="selected" if reviewed else "review_required",
        rule_id=rule_id,
        searched_source_ids=searched,
        selected_candidate_index=best[0][1] if reviewed else None,
    )


def derive_wire_length(
    *,
    route_length_km: Decimal,
    wire_mark: WireMark,
    sag_factor: Decimal,
) -> WireLengthDerivation | None:
    """Derive wire length only for explicit grouped single-conductor notation."""

    if not wire_mark.explicit_grouped_single_conductors:
        return None
    if wire_mark.phase_conductor_count != 3:
        return None
    if not route_length_km.is_finite() or route_length_km <= 0:
        raise ValueError("route length must be finite and positive")
    if not sag_factor.is_finite() or sag_factor != Decimal("1.02"):
        raise ValueError("only the approved sag factor 1.02 is supported")
    output = route_length_km * Decimal(wire_mark.phase_conductor_count) * sag_factor
    return WireLengthDerivation(
        derivation_id="derivation-wire-length-grouped-single-conductors",
        formula_id="wire_length.grouped_single_conductors",
        formula_version="1.0",
        expression="route_length_km * phase_conductor_count * sag_factor",
        inputs={
            "route_length_km": route_length_km,
            "phase_conductor_count": wire_mark.phase_conductor_count,
            "sag_factor": sag_factor,
            "wire_mark": wire_mark.normalized_mark,
            "construction_raw": wire_mark.raw_value,
        },
        output_value=output,
        output_unit="km",
    )
