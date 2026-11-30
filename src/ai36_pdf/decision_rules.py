"""Load and filter the evidence-scoped customer decisions."""

from __future__ import annotations

import json
from importlib.resources import files
from pathlib import Path
from typing import Any

from .validation import require_valid


_DEFAULT_REGISTER = "customer_decisions.v1.json"


def load_customer_decisions(path: str | Path | None = None) -> dict[str, Any]:
    """Load the decision register and reject malformed or duplicate decisions."""
    if path is not None:
        source = Path(path).expanduser().resolve()
    else:
        try:
            source = files("ai36_pdf.policy_data").joinpath(_DEFAULT_REGISTER)
        except ModuleNotFoundError as exc:
            if exc.name != "ai36_pdf.policy_data":
                raise
            # PYTHONPATH=src runs use the same register that setuptools packages.
            source = Path(__file__).resolve().parents[2] / "artifacts/rules" / _DEFAULT_REGISTER

    def reject_constant(value: str) -> None:
        raise ValueError(f"non-finite JSON number: {value}")

    payload = json.loads(source.read_text(encoding="utf-8"), parse_constant=reject_constant)
    require_valid("customer_decisions", payload)
    return payload


def decisions_for_document(
    document_sha256: str,
    *,
    page: int | None = None,
    path: str | Path | None = None,
) -> list[dict[str, Any]]:
    """Return global policy and exact-hash decisions applicable to a page.

    A sample-only decision without a document hash or an explicit global scope
    is deliberately not promoted to a rule for arbitrary PDFs.
    """
    applicable: list[dict[str, Any]] = []
    for decision in load_customer_decisions(path)["decisions"]:
        if _document_scope_matches(decision["scope"], document_sha256, page):
            applicable.append(decision)
    return applicable


def _document_scope_matches(
    scope: dict[str, Any], document_sha256: str, page: int | None
) -> bool:
    scoped_hash = scope.get("document_sha256")
    if scoped_hash is not None:
        if scope.get("kind") != "project-pdf" or scoped_hash != document_sha256:
            return False
    elif scope.get("applies_to") != "all_projects":
        return False
    pages = scope.get("pages") or ()
    return not pages or (page is not None and page in pages)


def decision_context_for_document(
    document_sha256: str,
    *,
    evidence_pages: list[int] | tuple[int, ...],
    path: str | Path | None = None,
) -> dict[str, list[dict[str, Any]]]:
    """Prepare runtime decision provenance and review issues for real evidence pages."""
    payload = load_customer_decisions(path)
    pages = sorted({int(page) for page in evidence_pages})
    review_issues: list[dict[str, Any]] = []
    public_decisions: list[dict[str, Any]] = []
    for decision in sorted(payload["decisions"], key=lambda item: item["answer_number"]):
        scope = decision["scope"]
        if scope.get("applies_to") == "all_projects" and _document_scope_matches(scope, document_sha256, None):
            matched_pages = []
        else:
            if scope.get("kind") != "project-pdf" or scope.get("document_sha256") != document_sha256:
                continue
            scoped_pages = scope.get("pages") or ()
            matched_pages = [page for page in pages if not scoped_pages or page in scoped_pages]
            if not matched_pages:
                continue
        public_decisions.append({
            "decision_id": decision["decision_id"],
            "answer_number": decision["answer_number"],
            "source_document": payload["source_document"],
            "scope": scope,
            "rule_ids": list(decision["rule_ids"]),
            "rules": [
                {key: rule[key] for key in (
                    "rule_id", "outcome", "statement", "field_keys",
                    "field_key_prefixes", "release_condition",
                ) if key in rule}
                for rule in decision["rules"]
            ],
            "applicable_pages": matched_pages,
        })
        for rule in decision["rules"]:
            if rule["outcome"] != "open":
                continue
            for issue_page in matched_pages or [None]:
                issue = {
                    "code": "CUSTOMER_DECISION_REVIEW_REQUIRED",
                    "severity": "warning",
                    "status": "open",
                    "message": rule["statement"],
                    "decision_id": decision["decision_id"],
                    "rule_id": rule["rule_id"],
                    "source_document": payload["source_document"],
                }
                if issue_page is not None:
                    issue["page"] = issue_page
                review_issues.append(issue)
    return {"applied_customer_decisions": public_decisions, "review_issues": review_issues}


def decisions_for_workbook(
    workbook_sha256: str,
    *,
    sheet: str | None = None,
    cell: str | None = None,
    path: str | Path | None = None,
) -> list[dict[str, Any]]:
    """Return only decisions whose registered workbook evidence matches.

    A sheet/cell-scoped rule is not returned until the caller supplies that
    exact target scope; sample observations therefore cannot become global
    material mappings by omitting location details.
    """
    applicable: list[dict[str, Any]] = []
    for decision in load_customer_decisions(path)["decisions"]:
        scope = decision["scope"]
        if scope.get("kind") == "canonical_template":
            if scope.get("source_workbook_sha256") == workbook_sha256 and sheet is None and cell is None:
                applicable.append(decision)
            continue

        workbook_scopes = scope.get("workbook_scopes")
        if workbook_scopes is not None:
            if sheet is None or cell is None:
                continue
            matches = any(
                scoped.get("sha256") == workbook_sha256
                and scoped.get("sheet") == sheet
                and cell in scoped.get("cells", ())
                for scoped in workbook_scopes
            )
            if matches:
                applicable.append(decision)
            continue

        # Backward-compatible exact-hash scopes for existing registers.
        hashes = set(scope.get("workbook_sha256s", ()))
        single_hash = scope.get("source_workbook_sha256")
        if single_hash is not None:
            hashes.add(single_hash)
        if workbook_sha256 not in hashes:
            continue
        scoped_sheet = scope.get("sheet")
        scoped_cells = scope.get("cells") or ()
        if scoped_sheet is not None and sheet != scoped_sheet:
            continue
        if scoped_cells and (cell is None or cell not in scoped_cells):
            continue
        applicable.append(decision)
    return applicable


def load_supplemental_policy(name: str) -> dict[str, Any]:
    """Load effective supplemental policy without replacing the original answers."""
    if name not in {'execution_approvals.v1.json', 'visual_corrections.v1.json', 'example_materials.v1.json', 'coordinate_bindings.v1.json'}:
        raise ValueError('Unknown supplemental policy')
    try:
        source = files('ai36_pdf.policy_data').joinpath(name)
    except ModuleNotFoundError:
        source = Path(__file__).resolve().parents[2]/'artifacts/rules'/name
    return json.loads(source.read_text('utf-8'))


def _approved_entity_alias(document_sha256, actual, approved, all_facts):
    """Bridge representations only through a present, source-bound drawing label."""
    if actual == approved:
        return True
    import re
    registered = re.fullmatch(r'support:plan:(\d+)', approved or '')
    if not registered or not str(actual).startswith('support:' + document_sha256[:12] + ':local:'):
        return False
    labels = [f for f in all_facts if f.get('entity_id') == actual
              and f.get('field_key') == 'support.drawing_label' and f.get('status') == 'present']
    if len(labels) != 1:
        return False
    label = re.fullmatch(r'(?:№|N[°º]?|No)\s*(\d+)', str(labels[0].get('normalized_value') or ''), re.I)
    return bool(label and label[1] == registered[1]
        and actual == f'support:{document_sha256[:12]}:local:{label[1]}' and any(
        p.get('document_sha256') == document_sha256 and p.get('page') is not None
        for p in labels[0].get('provenance', [])))


def material_gate_release(document_sha256, rule_id, fact, all_facts):
    """Release only the approved, evidenced ES1500 pair, not a typical page."""
    for approval in load_supplemental_policy('execution_approvals.v1.json')['approvals']:
        if approval['document_sha256'] != document_sha256 or approval['released_rule_id'] != rule_id:
            continue
        if not _approved_entity_alias(document_sha256, fact.get('entity_id'), approval['entity_id'], all_facts):
            continue
        pieces = str(fact.get('field_key', '')).split('.')
        if len(pieces) != 4 or pieces[:2] != ['material', approval['category']] or pieces[-1] not in {'mark', 'quantity'}:
            continue
        prefix = '.'.join(pieces[:3])+'.'
        pair = {kind: [candidate for candidate in all_facts
                       if candidate.get('field_key') == prefix+kind
                       and candidate.get('entity_id') == fact.get('entity_id')
                       and candidate.get('status') in {'present', 'derived'}]
                for kind in ('mark', 'quantity')}
        if any(len(values) != 1 for values in pair.values()):
            continue
        mark, quantity = pair['mark'][0], pair['quantity'][0]
        if (mark['normalized_value'] != approval['mark']
                or quantity['normalized_value'] != approval['quantity']
                or quantity.get('unit') != approval['unit']):
            continue
        if any(not set(approval['plan_pages']).issubset({p.get('page') for p in item.get('provenance', [])
                    if p.get('document_sha256') == document_sha256}) for item in (mark, quantity)):
            continue
        if any(not any(p.get('document_sha256') == document_sha256
                       and p.get('page') == approval['description_page']
                       and p.get('config', {}).get('rule_id') == 'material.explicit_description_and_plan.v1'
                       for p in item.get('provenance', [])) for item in (mark, quantity)):
            continue
        return approval
    return None


def select_support_family(document_sha256, poles):
    """Execute only the explicitly supported СВ-95 customer rule; keep rejected evidence."""
    decisions = decisions_for_document(document_sha256, page=24)
    decision = next((d for d in decisions if any(rule['rule_id'] == 'havan.support-type-sv95'
                    and rule['outcome'] in {'confirmed', 'limited'} for rule in d['rules'])), None)
    if decision is None:
        return poles, [], None
    selected = [pole for pole in poles if pole[0].startswith('СВ 95-')]
    rejected = [pole for pole in poles if pole not in selected]
    return selected, rejected, {'decision_id':decision['decision_id'],
        'rule_id':'havan.support-type-sv95', 'document_sha256':document_sha256,
        'action':'select_supported_family_without_inventing_full_mark',
        'status':'applied' if selected else 'blocked',
        'reason_code':'source_family_selected' if selected else 'approved_family_missing_from_source'}


