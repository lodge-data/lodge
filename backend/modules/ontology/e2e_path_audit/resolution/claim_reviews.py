"""Compact finding payloads for resolution claim-review actions."""

from __future__ import annotations

from typing import Any


def compact_claim_review_actions(
    conflict_samples: Any,
    *,
    compact_claim_samples: Any,
) -> list[dict[str, Any]]:
    if not isinstance(conflict_samples, list) or not conflict_samples:
        return []
    first = conflict_samples[0]
    if not isinstance(first, dict):
        return []
    actions: list[dict[str, Any]] = []
    for action in (first.get("claim_review_actions") or [])[:5]:
        if not isinstance(action, dict):
            continue
        actions.append(
            {
                "action": action.get("action"),
                "reason": action.get("reason"),
                "namespace": action.get("namespace"),
                "normalized_value": action.get("normalized_value"),
                "entity_count": int(action.get("entity_count") or 0),
                "claim_count": int(action.get("claim_count") or 0),
                "claim_samples": compact_claim_samples(action.get("claim_samples")),
            }
        )
    return actions


__all__ = ["compact_claim_review_actions"]
