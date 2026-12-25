"""Validate/apply multi-outcome adjudication through existing Lodge services.

Split out of ``multi_outcome_import.py`` (move-only).
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session

from backend.modules.ontology.identity_resolution.multi_outcome_import.planning import (
    _empty_plan_stats,
    plan_multi_outcome_identity_actions,
)
from backend.modules.ontology.identity_resolution.multi_outcome_import.types import (
    MultiOutcomeIdentityPlanResult,
    MultiOutcomeImportResult,
)
from backend.modules.ontology.identity_resolution.review_actions import (
    MAX_REVIEW_ACTION_BATCH_ROWS,
    ReviewActionImportResult,
    import_review_action_rows,
)
from backend.modules.ontology.identity_resolution.specialization_relationship_import import (
    RelationshipPlanImportResult,
    import_specialization_relationship_plan_rows,
)
from backend.modules.ontology.resolution.decisions import InvalidResolutionDecisionError


def import_multi_outcome_adjudication(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID | None = None,
    accepted_rows: list[dict[str, Any]] | None = None,
    packet_decision_rows: list[dict[str, Any]] | None = None,
    packet_pair_rows: list[dict[str, Any]] | None = None,
    relationship_rows: list[dict[str, Any]] | None = None,
    apply_identity: bool = False,
    apply_relationships: bool = False,
    accept_relationships: bool = False,
    batch_id: str | None = None,
    max_identity_actions: int = MAX_REVIEW_ACTION_BATCH_ROWS,
) -> MultiOutcomeImportResult:
    """Validate/apply multi-outcome adjudication through existing Lodge services."""

    if accept_relationships and not apply_relationships:
        identity_plan = MultiOutcomeIdentityPlanResult(actions=[], stats=_empty_plan_stats())
        relationship_import = RelationshipPlanImportResult(
            applied=False,
            accepted=False,
            batch_id=batch_id,
            stats={
                "rows": 0,
                "valid": 0,
                "created": 0,
                "updated": 0,
                "suppressed": 0,
                "accepted": 0,
            },
            errors=[{"line": None, "error": "accept_relationships requires apply_relationships"}],
        )
        return MultiOutcomeImportResult(
            batch_id=batch_id,
            identity_plan=identity_plan,
            identity_import=None,
            relationship_import=relationship_import,
            apply_identity=apply_identity,
            apply_relationships=apply_relationships,
            accept_relationships=accept_relationships,
        )

    identity_plan = plan_multi_outcome_identity_actions(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        accepted_rows=accepted_rows or [],
        packet_decision_rows=packet_decision_rows or [],
        packet_pair_rows=packet_pair_rows or [],
        max_actions=max_identity_actions,
    )
    identity_preflight = import_review_action_rows(
        session,
        rows=identity_plan.actions,
        project_id=project_id,
        tenant_id=tenant_id,
        actor_id=actor_id,
        apply=False,
        batch_id=batch_id,
    )
    relationship_preflight = import_specialization_relationship_plan_rows(
        session,
        rows=relationship_rows or [],
        project_id=project_id,
        tenant_id=tenant_id,
        actor_id=actor_id,
        apply=False,
        accept=False,
        batch_id=batch_id,
    )
    if identity_plan.errors or identity_preflight.errors or relationship_preflight.errors:
        return MultiOutcomeImportResult(
            batch_id=batch_id,
            identity_plan=identity_plan,
            identity_import=identity_preflight,
            relationship_import=relationship_preflight,
            apply_identity=apply_identity,
            apply_relationships=apply_relationships,
            accept_relationships=accept_relationships,
        )

    identity_result = identity_preflight
    if apply_identity and identity_plan.actions:
        identity_result = _apply_identity_actions_resilient(
            session,
            rows=identity_plan.actions,
            project_id=project_id,
            tenant_id=tenant_id,
            actor_id=actor_id,
            batch_id=batch_id,
        )
    relationship_result = relationship_preflight
    if apply_relationships and relationship_rows:
        relationship_result = import_specialization_relationship_plan_rows(
            session,
            rows=relationship_rows,
            project_id=project_id,
            tenant_id=tenant_id,
            actor_id=actor_id,
            apply=True,
            accept=accept_relationships,
            batch_id=batch_id,
        )
    return MultiOutcomeImportResult(
        batch_id=batch_id,
        identity_plan=identity_plan,
        identity_import=identity_result,
        relationship_import=relationship_result,
        apply_identity=apply_identity,
        apply_relationships=apply_relationships,
        accept_relationships=accept_relationships,
    )


def _apply_identity_actions_resilient(
    session: Session,
    *,
    rows: list[dict[str, Any]],
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID | None,
    batch_id: str | None,
) -> ReviewActionImportResult:
    """Apply identity actions while tolerating expected merge-induced staleness."""

    stats = {
        "rows": len(rows),
        "valid": 0,
        "accept_decision": 0,
        "reject_decision": 0,
        "applied": 0,
        "skipped_stale": 0,
    }
    errors: list[dict[str, Any]] = []
    reject_rows = [row for row in rows if row.get("action") == "reject_decision"]
    accept_rows = [row for row in rows if row.get("action") == "accept_decision"]
    if reject_rows:
        reject_result = import_review_action_rows(
            session,
            rows=reject_rows,
            project_id=project_id,
            tenant_id=tenant_id,
            actor_id=actor_id,
            apply=True,
            batch_id=batch_id,
        )
        for key, value in reject_result.stats.items():
            if key == "rows":
                continue
            if key in stats:
                stats[key] += value
            else:
                stats[key] = value
        errors.extend(reject_result.errors)
        if reject_result.errors:
            return ReviewActionImportResult(
                applied=False,
                batch_id=batch_id,
                stats=stats,
                errors=errors,
            )

    for line_number, row in enumerate(accept_rows, len(reject_rows) + 1):
        try:
            result = import_review_action_rows(
                session,
                rows=[row],
                project_id=project_id,
                tenant_id=tenant_id,
                actor_id=actor_id,
                apply=True,
                batch_id=batch_id,
            )
            for key, value in result.stats.items():
                if key == "rows":
                    continue
                if key in stats:
                    stats[key] += value
                else:
                    stats[key] = value
            if result.errors:
                if _all_stale_merge_errors(result.errors):
                    stats["valid"] += 1
                    stats["accept_decision"] += 1
                    stats["skipped_stale"] += 1
                    continue
                errors.extend(result.errors)
                break
        except (InvalidResolutionDecisionError, ValueError) as exc:
            if _is_stale_merge_skip(exc):
                stats["valid"] += 1
                stats["accept_decision"] += 1
                stats["skipped_stale"] += 1
                continue
            errors.append({"line": line_number, "error": str(exc)})
            break

    return ReviewActionImportResult(
        applied=not errors,
        batch_id=batch_id,
        stats=stats,
        errors=errors,
    )


def _is_stale_merge_skip(exc: Exception) -> bool:
    return _is_stale_merge_skip_message(str(exc))


def _all_stale_merge_errors(errors: list[dict[str, Any]]) -> bool:
    return bool(errors) and all(
        _is_stale_merge_skip_message(str(error.get("error") or error)) for error in errors
    )


def _is_stale_merge_skip_message(message: str) -> bool:
    return (
        "only proposed resolution decisions can be accepted" in message
        or "resolution decision endpoint was already retired" in message
        or "resolution decision no longer has two live endpoints" in message
        or "expected proposed" in message
    )
