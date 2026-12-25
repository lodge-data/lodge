"""Candidate retention helpers for aggregate-first resolution runs."""

from __future__ import annotations

from backend.models.knowledge.identity_resolution import EntityResolutionContract


def candidate_persistence_label(
    *,
    persist_candidates: bool,
    stored_count: int,
    generated_count: int,
) -> str:
    if not persist_candidates:
        return "preflight_only"
    if stored_count == generated_count:
        return "stored"
    if stored_count > 0:
        return "partially_stored"
    return "transient_decision_inputs"


def should_persist_decision_candidate(
    contract: EntityResolutionContract,
    action: str,
    *,
    default_retain_actions: set[str] | None = None,
) -> bool:
    policy = dict(contract.candidate_storage_policy or {})
    if policy.get("retain_decision_candidates") is True:
        return True
    persist_actions = set(policy.get("persist_actions") or default_retain_actions or [])
    return action in persist_actions


__all__ = ["candidate_persistence_label", "should_persist_decision_candidate"]
