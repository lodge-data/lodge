"""Action summaries for document-authority identifier repair."""

from __future__ import annotations

from typing import Any


def document_authority_action_summary(
    *,
    readiness: dict[str, Any],
    total_missing_document_entities: int,
    source_context_summary: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Summarize exact next actions for document-origin identifier gaps."""

    missing = max(0, int(total_missing_document_entities or 0))
    eligible_entities = _count(readiness, "policy_eligible_single_candidate_entities")
    eligible_groups = _count(readiness, "policy_eligible_single_candidate_groups")
    blocked_entities = _count(readiness, "policy_blocked_single_candidate_entities")
    blocked_groups = _count(readiness, "policy_blocked_single_candidate_groups")
    ambiguous_entities = _count(
        readiness,
        "ambiguous_local_authority_candidate_entities",
    )
    ambiguous_groups = _count(readiness, "ambiguous_local_authority_candidate_groups")
    no_authority_entities = _count(
        readiness,
        "entities_without_local_authority_candidates",
    )
    no_authority_groups = _count(
        readiness,
        "groups_without_local_authority_candidates",
    )
    source_context_summary = source_context_summary or {}
    source_repair_entities = min(
        no_authority_entities,
        _count(source_context_summary, "entities_with_other_source_context"),
    )
    source_repair_groups = min(
        no_authority_groups,
        _count(source_context_summary, "groups_with_other_source_context"),
    )
    external_entities = max(no_authority_entities - source_repair_entities, 0)
    external_groups = max(no_authority_groups - source_repair_groups, 0)
    actions = [
        _action(
            "backfill_local_authority_claims",
            entities=eligible_entities,
            groups=eligible_groups,
            automatic=True,
            reason="single_non_person_local_authority_candidate",
        ),
        _action(
            "blocked_by_resolution_policy",
            entities=blocked_entities,
            groups=blocked_groups,
            automatic=False,
            reason=str(readiness.get("policy_blocked_reason") or "policy_blocked"),
        ),
        _action(
            "resolve_ambiguous_local_authority",
            entities=ambiguous_entities,
            groups=ambiguous_groups,
            automatic=False,
            reason="multiple_same_name_local_authority_candidates",
        ),
        _action(
            "repair_source_context_projection",
            entities=source_repair_entities,
            groups=source_repair_groups,
            automatic=False,
            reason="inactive_or_non_spec_source_context_rows",
        ),
        _action(
            "enrich_external_authority_claims",
            entities=external_entities,
            groups=external_groups,
            automatic=False,
            reason="no_same_name_local_authority_candidate",
        ),
    ]
    actions = [item for item in actions if item["entities"] > 0 or item["groups"] > 0]
    accounted = sum(int(item["entities"]) for item in actions)
    return {
        "total_missing_document_entities": missing,
        "accounted_document_entities": accounted,
        "unaccounted_document_entities": max(missing - accounted, 0),
        "automatic_claim_copy_entities": eligible_entities,
        "source_context_repair_entities": source_repair_entities,
        "manual_or_external_resolution_entities": max(missing - eligible_entities, 0),
        "person_like_policy_blocked_entities": (
            blocked_entities if bool(readiness.get("person_like_entity_type")) else 0
        ),
        "primary_action": _primary_action(actions),
        "actions": actions,
    }


def _action(
    name: str,
    *,
    entities: int,
    groups: int,
    automatic: bool,
    reason: str,
) -> dict[str, Any]:
    return {
        "action": name,
        "entities": max(0, int(entities or 0)),
        "groups": max(0, int(groups or 0)),
        "automatic": automatic,
        "reason": reason,
    }


def _primary_action(actions: list[dict[str, Any]]) -> str:
    if not actions:
        return "none"
    priority = {
        "enrich_external_authority_claims": 4,
        "repair_source_context_projection": 4,
        "resolve_ambiguous_local_authority": 3,
        "blocked_by_resolution_policy": 2,
        "backfill_local_authority_claims": 1,
    }
    return max(
        actions,
        key=lambda item: (
            int(item["entities"]),
            priority.get(str(item["action"]), 0),
        ),
    )["action"]


def _count(readiness: dict[str, Any], key: str) -> int:
    return max(0, int(readiness.get(key) or 0))


__all__ = ["document_authority_action_summary"]
