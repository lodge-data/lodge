"""Backfill contract provenance for protected accepted review decisions."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.models.base import utcnow
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_CANDIDATE_REVIEW,
    RESOLUTION_RUN_COMPLETED,
    EntityResolutionRun,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.common import _active_contract

DETERMINISTIC_ACCEPTED_SOURCE_KINDS = ("hard_identifier", "composite_key")


def backfill_review_decision_resolution_provenance(
    session: Session,
    *,
    project: Project,
    dry_run: bool = True,
) -> dict[str, Any]:
    """Attach legacy protected review decisions to contract-backed review runs."""

    eligible = _eligible_decision_counts(session, project=project)
    results: list[dict[str, Any]] = []
    total_decisions = 0
    total_candidates = 0
    for row in eligible:
        entity_type = str(row["entity_type_name"])
        decision_count = int(row["decision_count"] or 0)
        contract = _active_contract(
            session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name=entity_type,
        )
        if contract is None:
            total_decisions += decision_count
            results.append(
                {
                    "entity_type": entity_type,
                    "status": "skipped",
                    "reason": "missing_active_contract",
                    "decision_count": decision_count,
                    "candidate_count": 0,
                    "run_id": None,
                }
            )
            continue
        if dry_run:
            candidate_count = decision_count
            run_id = None
        else:
            run = EntityResolutionRun(
                tenant_id=project.tenant_id,
                project_id=project.id,
                contract_id=contract.id,
                contract_version=contract.version,
                entity_type_name=entity_type,
                status=RESOLUTION_RUN_COMPLETED,
                engine="manual_review_backfill",
                started_at=utcnow(),
                completed_at=utcnow(),
                counts={
                    "accepted_review_backfill": decision_count,
                    "review": decision_count,
                    "decisions_written": decision_count,
                },
                metadata_json={
                    "source": "resolution_decision_provenance_backfill",
                    "contract_version": contract.version,
                },
            )
            session.add(run)
            session.flush()
            candidate_count = _insert_review_candidates(
                session,
                project=project,
                entity_type=entity_type,
                run_id=run.id,
                contract_id=contract.id,
                contract_version=contract.version,
            )
            _attach_run_to_decisions(
                session,
                project=project,
                entity_type=entity_type,
                run_id=run.id,
            )
            run.counts = {
                **dict(run.counts or {}),
                "accepted_review_backfill": candidate_count,
                "review": candidate_count,
                "decisions_written": candidate_count,
            }
            session.add(run)
            run_id = str(run.id)
        total_decisions += decision_count
        total_candidates += candidate_count
        results.append(
            {
                "entity_type": entity_type,
                "status": "dry_run" if dry_run else "completed",
                "decision_count": decision_count,
                "candidate_count": candidate_count,
                "contract_id": str(contract.id),
                "contract_version": contract.version,
                "run_id": run_id,
            }
        )
    if not dry_run and total_candidates:
        session.flush()
    return {
        "dry_run": dry_run,
        "decision_count": total_decisions,
        "candidate_count": total_candidates,
        "entity_types": results,
    }


def _eligible_decision_counts(
    session: Session,
    *,
    project: Project,
) -> list[dict[str, Any]]:
    rows = session.execute(
        text(
            """
            SELECT d.entity_type_name, count(*)::bigint AS decision_count
            FROM entity_resolution_decisions d
            WHERE d.project_id = :project_id
              AND ((:tenant_id IS NULL AND d.tenant_id IS NULL)
                   OR d.tenant_id = :tenant_id)
              AND d.status = 'accepted'
              AND d.protected IS TRUE
              AND d.resolution_run_id IS NULL
              AND NOT d.source_kind = ANY(:deterministic_source_kinds)
              AND NOT EXISTS (
                  SELECT 1
                  FROM entity_resolution_candidates c
                  WHERE c.decision_id = d.id
              )
            GROUP BY d.entity_type_name
            ORDER BY d.entity_type_name
            """
        ),
        _params(project),
    ).mappings()
    return [dict(row) for row in rows]


def _insert_review_candidates(
    session: Session,
    *,
    project: Project,
    entity_type: str,
    run_id: uuid.UUID,
    contract_id: uuid.UUID,
    contract_version: int,
) -> int:
    row = session.execute(
        text(
            """
            WITH eligible AS (
                SELECT d.*
                FROM entity_resolution_decisions d
                WHERE d.project_id = :project_id
                  AND ((:tenant_id IS NULL AND d.tenant_id IS NULL)
                       OR d.tenant_id = :tenant_id)
                  AND d.entity_type_name = :entity_type
                  AND d.status = 'accepted'
                  AND d.protected IS TRUE
                  AND d.resolution_run_id IS NULL
                  AND NOT d.source_kind = ANY(:deterministic_source_kinds)
                  AND NOT EXISTS (
                      SELECT 1
                      FROM entity_resolution_candidates existing
                      WHERE existing.decision_id = d.id
                  )
            ),
            inserted AS (
                INSERT INTO entity_resolution_candidates (
                    id,
                    tenant_id,
                    created_at,
                    updated_at,
                    project_id,
                    run_id,
                    contract_id,
                    contract_version,
                    entity_type_name,
                    pair_key,
                    source_entity_id,
                    candidate_entity_id,
                    source_kind,
                    score,
                    action,
                    explanation,
                    evidence,
                    decision_id
                )
                SELECT
                    gen_random_uuid(),
                    tenant_id,
                    now(),
                    now(),
                    project_id,
                    :run_id,
                    :contract_id,
                    :contract_version,
                    entity_type_name,
                    pair_key,
                    source_entity_id,
                    candidate_entity_id,
                    'manual_review_backfill',
                    1.0,
                    :review_action,
                    left(
                        'Backfilled provenance for protected accepted review decision: '
                        || coalesce(decision_note, evidence_value, ''),
                        4096
                    ),
                    jsonb_build_object(
                        'source', 'resolution_decision_provenance_backfill',
                        'decision_id', id::text,
                        'source_kind', source_kind,
                        'evidence_label', evidence_label,
                        'evidence_value', evidence_value
                    ),
                    id
                FROM eligible
                ON CONFLICT DO NOTHING
                RETURNING 1
            )
            SELECT count(*)::bigint AS inserted_count
            FROM inserted
            """
        ),
        {
            **_params(project),
            "entity_type": entity_type,
            "run_id": run_id,
            "contract_id": contract_id,
            "contract_version": contract_version,
            "review_action": RESOLUTION_CANDIDATE_REVIEW,
        },
    ).one()
    return int(row.inserted_count or 0)


def _attach_run_to_decisions(
    session: Session,
    *,
    project: Project,
    entity_type: str,
    run_id: uuid.UUID,
) -> int:
    row = session.execute(
        text(
            """
            WITH updated AS (
                UPDATE entity_resolution_decisions d
                SET resolution_run_id = :run_id,
                    updated_at = now()
                WHERE d.project_id = :project_id
                  AND ((:tenant_id IS NULL AND d.tenant_id IS NULL)
                       OR d.tenant_id = :tenant_id)
                  AND d.entity_type_name = :entity_type
                  AND d.status = 'accepted'
                  AND d.protected IS TRUE
                  AND d.resolution_run_id IS NULL
                  AND EXISTS (
                      SELECT 1
                      FROM entity_resolution_candidates c
                      WHERE c.decision_id = d.id
                        AND c.run_id = :run_id
                  )
                RETURNING 1
            )
            SELECT count(*)::bigint AS updated_count
            FROM updated
            """
        ),
        {
            **_params(project),
            "entity_type": entity_type,
            "run_id": run_id,
        },
    ).one()
    return int(row.updated_count or 0)


def _params(project: Project) -> dict[str, Any]:
    return {
        "tenant_id": project.tenant_id,
        "project_id": project.id,
        "deterministic_source_kinds": list(DETERMINISTIC_ACCEPTED_SOURCE_KINDS),
    }


__all__ = [
    "DETERMINISTIC_ACCEPTED_SOURCE_KINDS",
    "backfill_review_decision_resolution_provenance",
]
