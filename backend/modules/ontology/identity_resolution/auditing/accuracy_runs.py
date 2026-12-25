"""Latest-run summaries for identity-resolution accuracy audits."""

from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_ACCEPTED,
    RESOLUTION_DECISION_REJECTED,
)
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_CANDIDATE_REVIEW,
    RESOLUTION_RUN_COMPLETED,
    EntityResolutionCandidate,
    EntityResolutionRun,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.asset_contracts.types import (
    ENTITY_RESOLUTION_CONTRACT_WILDCARD,
)


def latest_run_payload(
    session: Session,
    *,
    project: Project,
    entity_type: str,
    sample_size: int,
) -> dict[str, Any] | None:
    # Wildcard-contract runs are stamped '*' and govern every entity type, so
    # the latest run for a concrete type includes them.
    stmt = (
        select(EntityResolutionRun)
        .where(col(EntityResolutionRun.project_id) == project.id)
        .where(
            col(EntityResolutionRun.entity_type_name).in_(
                [entity_type, ENTITY_RESOLUTION_CONTRACT_WILDCARD]
            )
        )
        .where(col(EntityResolutionRun.status) == RESOLUTION_RUN_COMPLETED)
        .order_by(col(EntityResolutionRun.completed_at).desc(), col(EntityResolutionRun.id).desc())
    )
    if project.tenant_id is None:
        stmt = stmt.where(col(EntityResolutionRun.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(EntityResolutionRun.tenant_id) == project.tenant_id)
    run = session.exec(stmt.limit(1)).one_or_none()
    if run is None:
        return None
    return {
        "id": str(run.id),
        "contract_id": str(run.contract_id),
        "contract_version": run.contract_version,
        "counts": dict(run.counts or {}),
        "metadata_json": dict(run.metadata_json or {}),
        "candidate_action_counts": _candidate_action_counts(session, run),
        "unresolved_review_candidates": _unresolved_review_candidate_count(session, run),
        "samples": _candidate_samples(session, run, sample_size=max(0, sample_size)),
    }


def _candidate_action_counts(
    session: Session,
    run: EntityResolutionRun,
) -> dict[str, int]:
    rows = session.execute(
        text(
            """
            SELECT action, count(*)::bigint AS row_count
            FROM entity_resolution_candidates
            WHERE run_id = :run_id
            GROUP BY action
            ORDER BY action ASC
            """
        ),
        {"run_id": run.id},
    ).all()
    return {str(row.action): int(row.row_count or 0) for row in rows}


def _unresolved_review_candidate_count(
    session: Session,
    run: EntityResolutionRun,
) -> int:
    row = session.execute(
        text(
            """
            SELECT count(*)::bigint AS row_count
            FROM entity_resolution_candidates c
            LEFT JOIN entity_resolution_decisions d
              ON d.id = c.decision_id
            WHERE c.run_id = :run_id
              AND c.action = :review_action
              AND (
                    c.decision_id IS NULL
                    OR d.status IS NULL
                    OR NOT d.status = ANY(:terminal_statuses)
              )
            """
        ),
        {
            "run_id": run.id,
            "review_action": RESOLUTION_CANDIDATE_REVIEW,
            "terminal_statuses": [
                RESOLUTION_DECISION_ACCEPTED,
                RESOLUTION_DECISION_REJECTED,
            ],
        },
    ).one()
    return int(row.row_count or 0)


def _candidate_samples(
    session: Session,
    run: EntityResolutionRun,
    *,
    sample_size: int,
) -> list[dict[str, Any]]:
    if sample_size <= 0:
        return []
    rows = session.exec(
        select(EntityResolutionCandidate)
        .where(col(EntityResolutionCandidate.run_id) == run.id)
        .order_by(col(EntityResolutionCandidate.score).desc(), col(EntityResolutionCandidate.id))
        .limit(sample_size)
    ).all()
    return [
        {
            "id": str(row.id),
            "action": row.action,
            "source_kind": row.source_kind,
            "score": row.score,
            "source_entity_id": str(row.source_entity_id) if row.source_entity_id else None,
            "candidate_entity_id": (
                str(row.candidate_entity_id) if row.candidate_entity_id else None
            ),
            "explanation": row.explanation,
            "evidence": dict(row.evidence or {}),
        }
        for row in rows
    ]
