"""Relationship quality checks for ontology E2E scale gates."""

from __future__ import annotations

from typing import Any

_INTEGRITY_COUNTER_LABELS = {
    "missing_endpoint_edges": "missing endpoint relationship edge(s)",
    "cross_scope_endpoint_edges": "cross-scope endpoint relationship edge(s)",
    "archived_endpoint_edges": "archived endpoint relationship edge(s)",
    "undefined_relationship_type_edges": "undefined relationship type edge(s)",
    "endpoint_type_mismatch_edges": "endpoint type mismatch edge(s)",
    "canonical_self_loop_edges": "canonical self-loop relationship edge(s)",
}


def relationship_quality_failures(audit: dict[str, Any]) -> list[str]:
    relationships = dict(audit.get("relationships") or {})
    if not relationships:
        return []

    failures: list[str] = []
    integrity = dict(relationships.get("integrity") or {})
    for key, label in _INTEGRITY_COUNTER_LABELS.items():
        count = int(integrity.get(key) or 0)
        if count:
            failures.append(f"relationship projection has {count} {label}")

    contribution_integrity = dict(relationships.get("contribution_integrity") or {})
    unbound = int(contribution_integrity.get("unbound_contributions") or 0)
    if unbound:
        failures.append(
            f"relationship projection has {unbound} unbound contribution(s)"
        )
    missing_relationship = int(
        contribution_integrity.get("missing_relationship_contributions") or 0
    )
    if missing_relationship:
        failures.append(
            "relationship projection has "
            f"{missing_relationship} contribution(s) pointing at missing relationships"
        )
    read_model_mismatches = int(
        contribution_integrity.get("relationship_read_model_mismatch_contributions")
        or 0
    )
    if read_model_mismatches:
        failures.append(
            "relationship projection has "
            f"{read_model_mismatches} contribution(s) mismatched with canonical relationships"
        )

    support = dict(relationships.get("support_distribution") or {})
    unsupported = int(support.get("unsupported_edges") or 0)
    if unsupported:
        failures.append(
            f"relationship projection has {unsupported} unsupported canonical edge(s)"
        )
    missing_evidence_locators = int(
        support.get("supported_edges_missing_evidence_locator") or 0
    )
    if missing_evidence_locators:
        failures.append(
            "relationship projection has "
            f"{missing_evidence_locators} supported edge(s) without evidence locator(s)"
        )
    return failures


__all__ = ["relationship_quality_failures"]
