"""Claim-level repair actions for protected identifier conflicts."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any


def claim_review_actions(
    claim_rows: Sequence[dict[str, Any]],
    *,
    duplicate_namespace: str,
    duplicate_value: str,
    claim_samples: Callable[[dict[str, Any]], list[dict[str, Any]]],
) -> list[dict[str, Any]]:
    actions: list[dict[str, Any]] = []
    duplicate_claims: list[dict[str, Any]] = []
    duplicate_entity_count = 0
    duplicate_claim_count = 0
    conflicting_values: list[dict[str, Any]] = []
    for row in claim_rows:
        namespace = str(row["namespace_name"])
        normalized_value = str(row["normalized_value"])
        claims = claim_samples(row)
        if namespace == duplicate_namespace and normalized_value == duplicate_value:
            duplicate_claims = claims
            duplicate_entity_count = int(row["entity_count"] or 0)
            duplicate_claim_count = int(row["claim_count"] or 0)
            continue
        if int(row["entity_count"] or 0) <= 0:
            continue
        conflicting_values.append(
            {
                "namespace": namespace,
                "normalized_value": normalized_value,
                "entity_count": int(row["entity_count"] or 0),
                "claim_count": int(row["claim_count"] or 0),
                "claim_samples": claims,
            }
        )
    if duplicate_claims:
        actions.append(
            {
                "action": "review_duplicate_identifier_claims",
                "reason": (
                    "The same identifier value appears on entities protected by "
                    "cannot-link decisions."
                ),
                "namespace": duplicate_namespace,
                "normalized_value": duplicate_value,
                "entity_count": duplicate_entity_count,
                "claim_count": duplicate_claim_count,
                "claim_samples": duplicate_claims,
            }
        )
    for value in conflicting_values:
        actions.append(
            {
                "action": "review_conflicting_identifier_claims",
                "reason": (
                    "A protected duplicate-identifier block also contains a different "
                    "identifier value for the same namespace."
                ),
                "namespace": value["namespace"],
                "normalized_value": value["normalized_value"],
                "entity_count": value["entity_count"],
                "claim_count": value["claim_count"],
                "claim_samples": value["claim_samples"],
            }
        )
    return actions


__all__ = ["claim_review_actions"]
