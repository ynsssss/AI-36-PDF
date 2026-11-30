"""Build the structured-facts stage from extracted candidate groups."""

from __future__ import annotations

import json
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable, Mapping

from .component_table_rows import infer_spatial_rows
from .contracts import Candidate, FactGroup, Provenance
from .metadata import coordinate_metadata_authorizes_geometry
from .rules import derive_wire_length, normalize_wire_mark, resolve_fact_group


def _json_value(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, Mapping):
        return {str(key): _json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    return value


def _candidate_dict(candidate: Candidate) -> dict[str, Any]:
    return _json_value(candidate.to_dict())


def _fact_id(group: FactGroup) -> str:
    return f"{group.field_key}:{group.entity_hint or 'document'}"


def _flatten_provenance(candidates: Iterable[Candidate]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for candidate in candidates:
        for provenance in candidate.provenance:
            value = provenance.to_dict()
            key = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
            if key not in seen:
                seen.add(key)
                result.append(value)
    return result


def _status(group: FactGroup) -> str:
    return {
        "selected": "present",
        "conflict": "conflict",
        "not_found": "not_found",
        "review_required": "unresolved",
    }.get(group.resolution_status, "unresolved")


def _selected_candidate(group: FactGroup) -> Candidate | None:
    index = group.selected_candidate_index
    if index is None or not 0 <= index < len(group.candidates):
        return None
    return group.candidates[index]


def _fact_from_group(group: FactGroup) -> dict[str, Any]:
    selected = _selected_candidate(group)
    status = _status(group)
    provenance = _flatten_provenance(group.candidates)
    if selected is None:
        raw_value = None
        normalized_value = None
        unit = None
        source_role = None
        confidence = {"ocr": None, "context": None}
    else:
        raw_value = _json_value(selected.raw_value)
        normalized_value = _json_value(selected.normalized_value)
        unit = selected.unit
        source_role = selected.source_role
        confidence = {
            "ocr": selected.ocr_confidence,
            "context": selected.context_confidence,
        }

    return {
        "fact_id": _fact_id(group),
        "field_key": group.field_key,
        "entity_id": group.entity_hint,
        "status": status,
        "raw_value": raw_value,
        "normalized_value": normalized_value,
        "unit": unit,
        "source_role": source_role,
        "candidates": [_candidate_dict(candidate) for candidate in group.candidates],
        "provenance": provenance,
        "confidence": confidence,
        "resolution": group.to_dict()["resolution"],
        "searched_source_ids": list(group.searched_source_ids),
        "derivation_id": None,
    }


def _group_index(groups: Iterable[FactGroup]) -> dict[tuple[str, str | None], FactGroup]:
    return {(group.field_key, group.entity_hint): group for group in groups}


def _selected_value(groups: Mapping[tuple[str, str | None], FactGroup], field_key: str, entity_hint: str | None) -> Any:
    group = groups.get((field_key, entity_hint))
    candidate = _selected_candidate(group) if group is not None else None
    return candidate.normalized_value if candidate is not None else None


def _grouped_construction(
    group: FactGroup | None, accepted_mark: Any
) -> Any:
    """Find the explicit `3×(1×…)` reading behind an accepted mark.

    The winning candidate may be a plain `1х70` reading from another page, so
    the grouped construction is searched among all candidates that normalize to
    the same accepted mark. A mark with no such candidate yields None and the
    formula stays unapplied.
    """
    if group is None or accepted_mark is None:
        return None
    for candidate in group.candidates:
        if candidate.normalized_value != accepted_mark:
            continue
        mark = normalize_wire_mark(str(candidate.raw_value))
        if mark.explicit_grouped_single_conductors and mark.phase_conductor_count == 3:
            return mark
    return None


_UNBOUND_COMPONENT_LABELS = {
    "specification",
    "support_type_reference",
    "support_type_specification",
    "support_category_specification",
    "grounding",
}


def _component_evidence(page: Mapping[str, Any], page_number: int) -> list[dict[str, Any]]:
    evidence: list[dict[str, Any]] = []
    native = page.get("native_text") or {}
    if isinstance(native, Mapping):
        for index, block in enumerate(native.get("blocks") or ()):
            if not isinstance(block, Mapping):
                continue
            text = str(block.get("text") or "").strip()
            if not text:
                continue
            item: dict[str, Any] = {"page": page_number, "source": "native_text",
                                    "block_index": index, "raw_text": text}
            if block.get("bbox_pt") is not None:
                item["bbox_pt"] = _json_value(block["bbox_pt"])
            if native.get("status"):
                item["source_status"] = native["status"]
            evidence.append(item)
        if not evidence and native.get("text"):
            evidence.append({"page": page_number, "source": "native_text",
                             "raw_text": str(native["text"])})

    ocr = page.get("ocr") or {}
    if isinstance(ocr, Mapping):
        for index, block in enumerate(ocr.get("blocks") or ()):
            if not isinstance(block, Mapping):
                continue
            text = str(block.get("text") or "").strip()
            if not text:
                continue
            item = {"page": page_number, "source": "ocr", "block_index": index,
                    "raw_text": text}
            if block.get("bbox_px") is not None:
                item["bbox_px"] = _json_value(block["bbox_px"])
            if ocr.get("engine"):
                item["engine"] = ocr["engine"]
            evidence.append(item)

    if evidence:
        return evidence

    # Older/minimal extraction artifacts may retain only classifier citations.
    for classification in page.get("classification") or ():
        if not isinstance(classification, Mapping):
            continue
        for source in classification.get("evidence") or ():
            if not isinstance(source, Mapping):
                continue
            item = {"page": page_number,
                    "source": source.get("source", "native_text"),
                    "raw_text": str(source.get("text") or "").strip()}
            for key in ("bbox_px", "bbox_pt", "block_index", "engine", "source_status"):
                if source.get(key) is not None:
                    item[key] = _json_value(source[key])
            if item["raw_text"]:
                evidence.append(item)
    return evidence


def _unbound_components(
    extracted_document: Mapping[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    document = extracted_document.get("document", {})
    document_sha256 = document.get("sha256")
    components: list[dict[str, Any]] = []
    issues: list[dict[str, Any]] = []
    for page in extracted_document.get("pages", ()):
        page_number = int(page["page"])
        labels = sorted({str(item.get("label")) for item in
                         page.get("classification", ())
                         if isinstance(item, Mapping) and item.get("label")})
        label_set = set(labels)
        if not label_set.intersection(_UNBOUND_COMPONENT_LABELS):
            continue
        # An explicit support/material matrix has its own parent-binding path;
        # never collapse it into an aggregate unbound component.
        if "support_material_matrix" in label_set:
            continue
        evidence = _component_evidence(page, page_number)
        if not evidence:
            continue

        tables = [table for table in page.get("tables") or ()
                  if isinstance(table, Mapping)]
        has_reconstructed_rows = any(table.get("logical_rows") for table in tables)
        table_entries = tables if has_reconstructed_rows else []
        if not table_entries:
            ocr = page.get("ocr") or {}
            native = page.get("native_text") or {}
            blocks = (ocr.get("blocks") if isinstance(ocr, Mapping) else None)
            if not blocks and isinstance(native, Mapping):
                blocks = native.get("blocks")
            spatial_rows = infer_spatial_rows(blocks or ())
            if spatial_rows:
                table_entries = [{
                    "table_id": "spatial-ocr",
                    "status": "spatial_cluster_review_required",
                    "logical_rows": [{
                        "row": row["row_index"],
                        "values": {
                            "raw_text": row["raw_text"],
                            "block_indices": row["block_indices"],
                            "raw_blocks": row["raw_blocks"],
                        },
                    } for row in spatial_rows],
                }]
            elif tables:
                table_entries = tables
            else:
                table_entries = [{"table_id": "page-aggregate",
                                  "status": "raw_evidence_only",
                                  "logical_rows": []}]
        if "support_category_specification" in label_set:
            reason = "support_category_without_individual_parent"
        elif "support_type_specification" in label_set:
            reason = "support_type_without_individual_parent"
        elif "support_type_reference" in label_set:
            reason = "support_reference_without_individual_parent"
        else:
            reason = "aggregate_specification_without_support_matrix"

        for table_index, table in enumerate(table_entries):
            table_id = str(table.get("table_id") or f"table-{table_index}")
            component_id = (f"unbound_component:{document_sha256 or 'document'}:"
                            f"page:{page_number}:table:{table_index}:{table_id}")
            raw_rows = []
            for row_index, row in enumerate(table.get("logical_rows") or ()):
                if not isinstance(row, Mapping):
                    continue
                source_index = row.get("row", row_index)
                if not isinstance(source_index, int):
                    source_index = row_index
                raw_rows.append({
                    "table_id": table_id,
                    "row_index": source_index,
                    "values": _json_value(row.get("values", {})),
                    "table_status": str(table.get("status") or "unresolved"),
                })
            components.append({
                "entity_id": component_id,
                "entity_type": "unbound_component",
                "is_aggregate": True,
                "document_sha256": document_sha256,
                "source_page": page_number,
                "source_labels": labels,
                "parent_entity_id": None,
                "binding_status": "unbound",
                "status": "unresolved",
                "unbound_reason": reason,
                "raw_rows": raw_rows,
                "evidence": evidence,
            })
            issues.append({
                "code": "UNBOUND_COMPONENT_PARENT_UNKNOWN",
                "severity": "blocker",
                "status": "open",
                "message": "Aggregate material evidence is preserved, but no individual support parent is established; it is not written to support rows.",
                "affected_paths": [f"/unbound_components/{len(components) - 1}/parent_entity_id"],
                "source_page": page_number,
                "entity_id": component_id,
            })
    return components, issues


def _entity_table(
    document: Mapping[str, Any],
    facts: Iterable[Mapping[str, Any]],
    unbound_components: Iterable[Mapping[str, Any]],
    project_metadata: Mapping[str, Any] | None,
    support_parents: Mapping[str, str] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Build a hash-scoped entity tree without promoting source refs to IDs."""
    document_sha256 = str(document["sha256"])
    project_entity_id = (
        f"project:{project_metadata['object_id']}:pd:{project_metadata['pd_id']}"
        if project_metadata is not None
        else f"project:doc:{document_sha256}"
    )
    fact_list = list(facts)
    by_entity: dict[str, list[Mapping[str, Any]]] = {}
    for fact in fact_list:
        entity_id = fact.get("entity_id")
        if isinstance(entity_id, str) and entity_id:
            by_entity.setdefault(entity_id, []).append(fact)

    entities: dict[str, dict[str, Any]] = {
        project_entity_id: {
            "entity_id": project_entity_id,
            "entity_type": "project",
            "document_sha256": document_sha256,
            "parent_entity_id": None,
            "status": "identified" if project_metadata is not None else "provisional",
            "identifiers": [
                {"kind": "source_document_sha256", "value": document_sha256, "status": "confirmed"}
            ],
            "source_labels": ["project"],
            "evidence_fact_ids": sorted(fact.get("fact_id", "") for fact in by_entity.get(project_entity_id, ())),
        }
    }
    if project_metadata is not None:
        entities[project_entity_id]["identifiers"].extend([
            {"kind": "object_id", "value": str(project_metadata["object_id"]), "status": "confirmed"},
            {"kind": "object_code", "value": str(project_metadata["object_code"]), "status": "confirmed"},
            {"kind": "pd_id", "value": str(project_metadata["pd_id"]), "status": "confirmed"},
            {"kind": "pd_number", "value": str(project_metadata["pd_number"]), "status": "confirmed"},
            *[
                {"kind": "source_file_id", "value": str(file_id), "status": "confirmed"}
                for file_id in project_metadata["file_ids"]
            ],
        ])

    line_ids = sorted(entity_id for entity_id in by_entity if entity_id.startswith("line:"))
    for entity_id in line_ids:
        reference = entity_id.partition(":")[2]
        entities[entity_id] = {
            "entity_id": entity_id,
            "entity_type": "line",
            "document_sha256": document_sha256,
            "parent_entity_id": project_entity_id,
            "status": "provisional",
            "identifiers": ([{
                "kind": "source_line_reference", "value": reference, "status": "unresolved",
            }] if reference and reference != "unknown" else []),
            "source_labels": sorted({str(fact.get("field_key")) for fact in by_entity[entity_id]}),
            "evidence_fact_ids": sorted(str(fact.get("fact_id", "")) for fact in by_entity[entity_id]),
        }

    issues: list[dict[str, Any]] = []
    support_ids = sorted(entity_id for entity_id in by_entity if entity_id.startswith("support:"))
    for entity_id in support_ids:
        reference = entity_id.partition(":")[2]
        parent_id = (support_parents or {}).get(entity_id)
        if parent_id not in line_ids:
            parent_id = None
        entities[entity_id] = {
            "entity_id": entity_id,
            "entity_type": "support",
            "document_sha256": document_sha256,
            "parent_entity_id": parent_id,
            "status": "provisional" if reference and reference != "unknown" else "unresolved",
            "identifiers": ([{
                "kind": "source_support_reference", "value": reference, "status": "unresolved",
            }] if reference and reference != "unknown" else []),
            "source_labels": sorted({str(fact.get("field_key")) for fact in by_entity[entity_id]}),
            "evidence_fact_ids": sorted(str(fact.get("fact_id", "")) for fact in by_entity[entity_id]),
        }
        if parent_id is None:
            issues.append({
                "code": "ENTITY_PARENT_UNRESOLVED",
                "severity": "warning",
                "status": "open",
                "message": f"support reference {entity_id!r} has no uniquely identified parent line",
                "affected_paths": [f"/entities/{entity_id}"],
            })

    for entity_id, entity_facts in sorted(by_entity.items()):
        if entity_id in entities:
            continue
        if entity_id.startswith("project:"):
            entity_type = "unresolved_reference"
        elif entity_id.startswith("support:"):
            entity_type = "support"
        elif entity_id.startswith("equipment:"):
            entity_type = "equipment"
        elif entity_id.startswith("material:"):
            entity_type = "material"
        else:
            entity_type = "unresolved_reference"
        entities[entity_id] = {
            "entity_id": entity_id,
            "entity_type": entity_type,
            "document_sha256": document_sha256,
            "parent_entity_id": None,
            "status": "unresolved",
            "identifiers": [{
                "kind": "source_entity_reference", "value": entity_id, "status": "unresolved",
            }],
            "source_labels": sorted({str(fact.get("field_key")) for fact in entity_facts}),
            "evidence_fact_ids": sorted(str(fact.get("fact_id", "")) for fact in entity_facts),
        }
        if entity_type in {"equipment", "material"}:
            issues.append({
                "code": "ENTITY_PARENT_UNRESOLVED",
                "severity": "warning",
                "status": "open",
                "message": f"{entity_type} entity {entity_id!r} has no evidence-bound parent",
                "affected_paths": [f"/entities/{entity_id}"],
            })

    for component in unbound_components:
        entity_id = str(component["entity_id"])
        entities[entity_id] = {
            "entity_id": entity_id,
            "entity_type": "unbound_component",
            "document_sha256": str(component.get("document_sha256") or document_sha256),
            "parent_entity_id": None,
            "status": "unresolved",
            "identifiers": [],
            "source_labels": list(component.get("source_labels") or ()),
            "evidence_fact_ids": [],
        }

    return [entities[key] for key in sorted(entities)], issues


def build_structured_facts(
    extracted_document: Mapping[str, Any],
    groups: Iterable[FactGroup],
    *,
    sag_factor: Decimal | None = None,
    support_parents: Mapping[str, str] | None = None,
    project_metadata: Mapping[str, Any] | None = None,
    customer_decision_context: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Serialize facts, review issues, and explicitly enabled derivations."""

    group_list = list(groups)
    document = extracted_document.get("document", {})
    coordinates: Mapping[str, Any] = {}
    if project_metadata is not None:
        if project_metadata.get("source_document_sha256") != document.get("sha256"):
            raise ValueError("project metadata source_document_sha256 does not match extracted PDF")
        coordinates_value = project_metadata.get("coordinates")
        coordinates = coordinates_value if isinstance(coordinates_value, Mapping) else {}
        date_value = project_metadata.get("oo.plan_comissioning_date")
        if date_value is not None:
            metadata_provenance = Provenance(
                document_sha256=str(project_metadata["source_document_sha256"]),
                page=None,
                bbox_px=None,
                method="metadata",
                engine=str(project_metadata["source_system"]),
                config={
                    "source_field": "oo.plan_comissioning_date",
                    "source_system": project_metadata["source_system"],
                    "source_record_id": project_metadata["source_record_id"],
                    "source_metadata_sha256": project_metadata["source_metadata_sha256"],
                    "object_id": project_metadata["object_id"],
                    "object_code": project_metadata["object_code"],
                    "pd_id": project_metadata["pd_id"],
                    "pd_number": project_metadata["pd_number"],
                    "file_ids": list(project_metadata["file_ids"]),
                },
                render_dpi=None,
            )
            candidate = Candidate(
                raw_value=date_value,
                normalized_value=date_value,
                unit=None,
                semantic_type="date",
                source_role="metadata",
                provenance=(metadata_provenance,),
                ocr_confidence=None,
                context_confidence=None,
            )
            group_list.append(
                resolve_fact_group(
                    field_key="commissioning.date",
                    entity_hint=(
                        f"project:{project_metadata['object_id']}:pd:{project_metadata['pd_id']}"
                    ),
                    candidates=(candidate,),
                    searched_source_ids=(f"metadata:{project_metadata['source_record_id']}",),
                    rule_id="commissioning_date.metadata_source_only.v1",
                )
            )
        else:
            group_list.append(
                resolve_fact_group(
                    field_key="commissioning.date",
                    entity_hint=f"project:{project_metadata['object_id']}:pd:{project_metadata['pd_id']}",
                    candidates=(),
                    searched_source_ids=(
                        f"metadata:{project_metadata['source_record_id']}",
                        "metadata-field:oo.plan_comissioning_date",
                    ),
                    rule_id="commissioning_date.metadata_source_only.v1",
                )
            )
    geometry_authorized = coordinate_metadata_authorizes_geometry(coordinates)
    group_list = [
        resolve_fact_group(
            field_key=group.field_key,
            entity_hint=group.entity_hint,
            candidates=group.candidates,
            searched_source_ids=group.searched_source_ids,
            rule_id=group.rule_id or "source_precedence.v1",
            geometry_authorized=geometry_authorized,
        )
        if group.field_key.startswith("geometry.")
        else group
        for group in group_list
    ]
    group_tuple = tuple(group_list)
    facts = [_fact_from_group(group) for group in group_tuple]
    review_issues = [dict(issue) for issue in extracted_document.get("review_issues", [])]
    if customer_decision_context is not None:
        review_issues.extend(
            dict(issue) for issue in customer_decision_context.get("review_issues", ())
        )
    unbound_components, component_issues = _unbound_components(extracted_document)
    review_issues.extend(component_issues)
    for index, group in enumerate(group_tuple):
        if group.resolution_status == "not_found":
            review_issues.append(
                {
                    "code": "FACT_NOT_FOUND",
                    "severity": "warning",
                    "status": "open",
                    "message": f"No candidate found for {group.field_key}",
                    "affected_paths": [f"/facts/{index}"],
                    "searched_source_ids": list(group.searched_source_ids),
                }
            )
        elif group.resolution_status == "conflict":
            review_issues.append(
                {
                    "code": "FACT_CONFLICT",
                    "severity": "blocker",
                    "status": "open",
                    "message": f"Conflicting candidates for {group.field_key}",
                    "affected_paths": [f"/facts/{index}"],
                }
            )
        elif group.resolution_status == "review_required":
            review_issues.append(
                {
                    "code": "FACT_REVIEW_REQUIRED",
                    "severity": "warning",
                    "status": "open",
                    "message": f"Manual review required for {group.field_key}",
                    "affected_paths": [f"/facts/{index}"],
                }
            )

    derivations: list[dict[str, Any]] = []
    if sag_factor is not None:
        indexed = _group_index(group_tuple)
        entity_hints = sorted(
            {
                entity_hint
                for (field_key, entity_hint) in indexed
                if field_key in {"length.route_km", "conductor.mark"}
            },
            key=lambda item: item or "",
        )
        for entity_hint in entity_hints:
            route = _selected_value(indexed, "length.route_km", entity_hint)
            mark_group = indexed.get(("conductor.mark", entity_hint))
            mark_value = _selected_value(indexed, "conductor.mark", entity_hint)
            grouped_mark = _grouped_construction(mark_group, mark_value)
            if route is None or grouped_mark is None:
                continue
            try:
                route_decimal = Decimal(str(route).replace(",", "."))
            except (InvalidOperation, ValueError):
                continue
            derivation = derive_wire_length(
                route_length_km=route_decimal,
                wire_mark=grouped_mark,
                sag_factor=sag_factor,
            )
            if derivation is None:
                continue
            derivations.append(_json_value(derivation.to_dict()))
            wire_group = indexed.get(("length.wire_km", entity_hint))
            if wire_group is not None:
                wire_fact_id = _fact_id(wire_group)
                for fact in facts:
                    if fact["fact_id"] == wire_fact_id:
                        fact["derivation_id"] = derivation.derivation_id
            else:
                provenance_candidates = [
                    group.candidates[0]
                    for group in (
                        indexed.get(("length.route_km", entity_hint)),
                        indexed.get(("conductor.mark", entity_hint)),
                    )
                    if group is not None and group.candidates
                ]
                facts.append(
                    {
                        "fact_id": f"length.wire_km:{entity_hint or 'document'}",
                        "field_key": "length.wire_km",
                        "entity_id": entity_hint,
                        "status": "derived",
                        "raw_value": None,
                        "normalized_value": str(derivation.output_value),
                        "unit": derivation.output_unit,
                        "source_role": "computed",
                        "candidates": [],
                        "provenance": _flatten_provenance(provenance_candidates),
                        "confidence": {"ocr": None, "context": 1.0},
                        "resolution": {
                            "status": "selected",
                            "rule_id": derivation.formula_id,
                            "searched_source_ids": [],
                            "selected_candidate_index": None,
                        },
                        "searched_source_ids": [],
                        "derivation_id": derivation.derivation_id,
                    }
                )

    entities, entity_issues = _entity_table(
        document,
        facts,
        unbound_components,
        project_metadata,
        support_parents,
    )
    review_issues.extend(entity_issues)

    return {
        "schema_version": "1.0",
        "document": dict(extracted_document.get("document", {})),
        "facts": facts,
        "entities": entities,
        "applied_customer_decisions": (
            [dict(decision) for decision in customer_decision_context.get("applied_customer_decisions", ())]
            if customer_decision_context is not None else []
        ),
        "unbound_components": unbound_components,
        "derivations": derivations,
        "review_issues": review_issues,
        **({"project_metadata": dict(project_metadata)} if project_metadata is not None else {}),
    }
