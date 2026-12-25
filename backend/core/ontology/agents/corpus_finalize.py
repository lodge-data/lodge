"""Per-chunk projection-run finalization for semantic corpus processing."""

from __future__ import annotations

from typing import Any

from backend.modules.ontology.projection.contract import (
    PROJECTION_RUN_STATUS_BLOCKED,
    complete_projection_run,
    mark_projection_stage,
)


def finalize_chunk_projection(
    session,
    *,
    projection_run,
    chunk_created: int,
    chunk_merged: int,
    chunk_reused: int,
    chunk_resolution_decisions: list[str],
    chunk_resolution_blocked: bool,
    chunk_resolution_attempts: list[dict[str, Any]],
) -> None:
    mark_projection_stage(
        session,
        projection_run,
        stage="entity_projection",
        status="completed",
        details={
            "created": chunk_created,
            "merged": chunk_merged,
            "reused": chunk_reused,
        },
    )
    if chunk_resolution_decisions:
        mark_projection_stage(
            session,
            projection_run,
            stage="entity_resolution",
            status="blocked" if chunk_resolution_blocked else "completed",
            details={
                "decision_ids": chunk_resolution_decisions,
                "attempts": chunk_resolution_attempts,
            },
        )
        mark_projection_stage(
            session,
            projection_run,
            stage="review_decisions",
            status="pending" if chunk_resolution_blocked else "completed",
            details={"decision_ids": chunk_resolution_decisions},
        )
    else:
        mark_projection_stage(
            session,
            projection_run,
            stage="entity_resolution",
            status="skipped",
            details={
                "reason": "no cross-registry LLM merge proposed",
                "attempts": chunk_resolution_attempts,
            },
        )
        mark_projection_stage(
            session,
            projection_run,
            stage="review_decisions",
            status="skipped",
            details={"reason": "no resolution decisions proposed"},
        )
    mark_projection_stage(
        session,
        projection_run,
        stage="profile_consolidation",
        status="completed",
        details={
            "profiles_materialized": chunk_created,
            "profiles_refreshed": chunk_merged,
            "profiles_reused": chunk_reused,
        },
    )
    mark_projection_stage(
        session,
        projection_run,
        stage="graph_writes",
        status="completed",
        details={
            "entity_contributions": chunk_created + chunk_merged + chunk_reused,
            "relationships": 0,
        },
    )
    complete_projection_run(
        session,
        projection_run,
        status=(PROJECTION_RUN_STATUS_BLOCKED if chunk_resolution_blocked else "completed"),
        failure_summary=(
            "Entity resolution decision needs review" if chunk_resolution_blocked else None
        ),
        metadata={
            "entities_created": chunk_created,
            "entities_merged": chunk_merged,
            "entities_reused": chunk_reused,
            "resolution_decision_ids": chunk_resolution_decisions,
            "relationships": 0,
            "relationships_deferred": True,
        },
    )
    session.commit()


__all__ = ["finalize_chunk_projection"]
