"""Accepted-decision quality metrics for identity-resolution audits."""

from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.modules.ontology.e2e_path_audit.shared import (
    base_params,
    tenant_predicate_sql,
)
from backend.modules.ontology.identity_resolution.person_types import PERSON_LIKE_ENTITY_TYPES

CONTRACT_BACKED_ACCEPTED_SOURCE_KINDS = ("hard_identifier", "composite_key")


def _decision_type_scope_sql(alias: str = "d") -> str:
    """Membership of a decision row in one concrete entity-type audit slice.

    Wildcard-contract runs stamp decisions with entity_type_name '*', so an
    exact match on the audited concrete type reads zero rows and the gate
    stays silently green. A '*'-stamped decision belongs to the concrete
    slice of its endpoints: the live entity's type when the endpoint still
    exists, else the point-in-time snapshot type (accepted merges delete the
    retired entity).
    """

    return f"""(
        {alias}.entity_type_name = :entity_type
        OR (
            {alias}.entity_type_name = '*'
            AND :entity_type IN (
                COALESCE(
                    (
                        SELECT scope_entity.entity_type
                        FROM entities scope_entity
                        WHERE scope_entity.id = {alias}.source_entity_id
                    ),
                    {alias}.source_entity_snapshot ->> 'entity_type'
                ),
                COALESCE(
                    (
                        SELECT scope_entity.entity_type
                        FROM entities scope_entity
                        WHERE scope_entity.id = {alias}.candidate_entity_id
                    ),
                    {alias}.candidate_entity_snapshot ->> 'entity_type'
                )
            )
        )
    )"""


def _hard_identifier_support_cte() -> str:
    return f"""
        WITH hard_identifier_decisions AS (
            SELECT d.*
            FROM entity_resolution_decisions d
            WHERE d.project_id = :project_id
              AND {tenant_predicate_sql("d")}
              AND {_decision_type_scope_sql("d")}
              AND d.status = 'accepted'
              AND d.source_kind = 'hard_identifier'
        ),
        support AS (
            SELECT
                d.id,
                d.evidence_label,
                d.evidence_value,
                d.source_entity_snapshot ->> 'canonical_name' AS source_name,
                d.candidate_entity_snapshot ->> 'canonical_name' AS candidate_name,
                EXISTS (
                    SELECT 1
                    FROM entity_identifier_claims claim
                    WHERE claim.project_id = d.project_id
                      AND ((d.tenant_id IS NULL AND claim.tenant_id IS NULL)
                           OR claim.tenant_id = d.tenant_id)
                      AND claim.entity_id = d.source_entity_id
                      AND (
                            d.entity_type_name = '*'
                            OR claim.entity_type_name = d.entity_type_name
                      )
                      AND claim.namespace_name = d.evidence_label
                      AND claim.normalized_value = d.evidence_value
                      AND claim.revoked_at IS NULL
                ) AS source_supported,
                EXISTS (
                    SELECT 1
                    FROM entity_identifier_claims claim
                    WHERE claim.project_id = d.project_id
                      AND ((d.tenant_id IS NULL AND claim.tenant_id IS NULL)
                           OR claim.tenant_id = d.tenant_id)
                      AND claim.entity_id = d.candidate_entity_id
                      AND (
                            d.entity_type_name = '*'
                            OR claim.entity_type_name = d.entity_type_name
                      )
                      AND claim.namespace_name = d.evidence_label
                      AND claim.normalized_value = d.evidence_value
                      AND claim.revoked_at IS NULL
                ) AS candidate_supported
            FROM hard_identifier_decisions d
        )
    """


def decision_quality_by_entity_type(
    session: Session,
    project: Project,
    *,
    entity_type: str,
    sample_size: int,
) -> dict[str, Any]:
    counts = _decision_quality_counts(session, project, entity_type=entity_type)
    stale_contract_backing = _stale_contract_backing_counts(
        session,
        project,
        entity_type=entity_type,
    )
    return {
        **counts,
        **stale_contract_backing,
        "unsafe_contract_backed_decisions": stale_contract_backing[
            "stale_contract_backed_decisions"
        ],
        "accepted_by_source_kind": _accepted_by_source_kind(
            session,
            project,
            entity_type=entity_type,
        ),
        "unsafe_accepted_samples": _unsafe_accepted_samples(
            session,
            project,
            entity_type=entity_type,
            sample_size=sample_size,
        ),
        "stale_contract_backed_samples": _stale_contract_backed_samples(
            session,
            project,
            entity_type=entity_type,
            sample_size=sample_size,
        ),
    }


def _decision_quality_counts(
    session: Session,
    project: Project,
    *,
    entity_type: str,
) -> dict[str, int]:
    row = session.execute(
        text(
            f"""
            WITH decisions AS (
                SELECT
                    d.*,
                    (
                        d.source_kind = ANY(:contract_source_kinds)
                        OR d.resolution_run_id IS NOT NULL
                        OR EXISTS (
                            SELECT 1
                            FROM entity_resolution_candidates c
                            WHERE c.decision_id = d.id
                              AND c.contract_id IS NOT NULL
                        )
                    ) AS contract_backed
                FROM entity_resolution_decisions d
                WHERE d.project_id = :project_id
                  AND {tenant_predicate_sql("d")}
                  AND {_decision_type_scope_sql("d")}
            )
            SELECT
                count(*) FILTER (WHERE status = 'accepted')::bigint
                    AS accepted_total,
                count(*) FILTER (
                    WHERE status = 'accepted'
                      AND contract_backed
                )::bigint AS accepted_contract_backed,
                count(*) FILTER (
                    WHERE status = 'accepted'
                      AND NOT contract_backed
                      AND protected
                )::bigint AS accepted_review_backed,
                count(*) FILTER (
                    WHERE status = 'accepted'
                      AND NOT contract_backed
                )::bigint AS accepted_non_contract,
                count(*) FILTER (
                    WHERE status = 'accepted'
                      AND NOT contract_backed
                      AND NOT protected
                )::bigint AS accepted_unprotected_non_contract,
                count(*) FILTER (
                    WHERE status = 'accepted'
                      AND NOT contract_backed
                      AND :entity_type = ANY(:person_like_types)
                )::bigint AS accepted_person_like_non_contract,
                count(*) FILTER (
                    WHERE status = 'proposed'
                )::bigint AS proposed_total
            FROM decisions
            """
        ),
        {
            **base_params(project),
            "entity_type": entity_type,
            "contract_source_kinds": list(CONTRACT_BACKED_ACCEPTED_SOURCE_KINDS),
            "person_like_types": list(PERSON_LIKE_ENTITY_TYPES),
        },
    ).one()
    accepted_unprotected = int(row.accepted_unprotected_non_contract or 0)
    accepted_person_like = int(row.accepted_person_like_non_contract or 0)
    return {
        "accepted_total": int(row.accepted_total or 0),
        "accepted_contract_backed": int(row.accepted_contract_backed or 0),
        "accepted_review_backed": int(row.accepted_review_backed or 0),
        "accepted_non_contract": int(row.accepted_non_contract or 0),
        "accepted_unprotected_non_contract": accepted_unprotected,
        "accepted_person_like_non_contract": accepted_person_like,
        "unsafe_accepted_non_contract": max(accepted_unprotected, accepted_person_like),
        "proposed_total": int(row.proposed_total or 0),
    }


def _stale_contract_backing_counts(
    session: Session,
    project: Project,
    *,
    entity_type: str,
) -> dict[str, int]:
    row = session.execute(
        text(
            f"""
            {_hard_identifier_support_cte()}
            SELECT
                count(*) FILTER (
                    WHERE NOT source_supported OR NOT candidate_supported
                )::bigint AS stale_contract_backed_decisions,
                count(*) FILTER (WHERE NOT source_supported)::bigint
                    AS stale_source_hard_identifier_decisions,
                count(*) FILTER (WHERE NOT candidate_supported)::bigint
                    AS stale_candidate_hard_identifier_decisions
            FROM support
            """
        ),
        {**base_params(project), "entity_type": entity_type},
    ).one()
    return {
        "stale_contract_backed_decisions": int(row.stale_contract_backed_decisions or 0),
        "stale_source_hard_identifier_decisions": int(
            row.stale_source_hard_identifier_decisions or 0
        ),
        "stale_candidate_hard_identifier_decisions": int(
            row.stale_candidate_hard_identifier_decisions or 0
        ),
    }


def _accepted_by_source_kind(
    session: Session,
    project: Project,
    *,
    entity_type: str,
) -> list[dict[str, Any]]:
    rows = session.execute(
        text(
            f"""
            SELECT
                d.source_kind,
                d.evidence_label,
                d.protected,
                count(*)::bigint AS decision_count
            FROM entity_resolution_decisions d
            WHERE d.project_id = :project_id
              AND {tenant_predicate_sql("d")}
              AND {_decision_type_scope_sql("d")}
              AND d.status = 'accepted'
            GROUP BY d.source_kind, d.evidence_label, d.protected
            ORDER BY decision_count DESC, d.source_kind ASC, d.evidence_label ASC
            """
        ),
        {**base_params(project), "entity_type": entity_type},
    ).all()
    return [
        {
            "source_kind": str(row.source_kind),
            "evidence_label": str(row.evidence_label),
            "protected": bool(row.protected),
            "count": int(row.decision_count or 0),
        }
        for row in rows
    ]


def _stale_contract_backed_samples(
    session: Session,
    project: Project,
    *,
    entity_type: str,
    sample_size: int,
) -> list[dict[str, Any]]:
    if sample_size <= 0:
        return []
    rows = session.execute(
        text(
            f"""
            {_hard_identifier_support_cte()}
            SELECT *
            FROM support
            WHERE NOT source_supported OR NOT candidate_supported
            ORDER BY id ASC
            LIMIT :sample_size
            """
        ),
        {
            **base_params(project),
            "entity_type": entity_type,
            "sample_size": max(0, sample_size),
        },
    ).all()
    return [
        {
            "decision_id": str(row.id),
            "evidence_label": str(row.evidence_label),
            "evidence_value": str(row.evidence_value),
            "source_name": row.source_name,
            "candidate_name": row.candidate_name,
            "source_supported": bool(row.source_supported),
            "candidate_supported": bool(row.candidate_supported),
        }
        for row in rows
    ]


def _unsafe_accepted_samples(
    session: Session,
    project: Project,
    *,
    entity_type: str,
    sample_size: int,
) -> list[dict[str, Any]]:
    if sample_size <= 0:
        return []
    rows = session.execute(
        text(
            f"""
            SELECT
                d.id,
                d.source_kind,
                d.evidence_label,
                d.evidence_value,
                d.protected,
                d.source_entity_snapshot ->> 'canonical_name' AS source_name,
                d.candidate_entity_snapshot ->> 'canonical_name' AS candidate_name,
                (
                    lower(coalesce(d.source_entity_snapshot ->> 'canonical_name', ''))
                    = lower(coalesce(d.candidate_entity_snapshot ->> 'canonical_name', ''))
                ) AS same_normalized_name
            FROM entity_resolution_decisions d
            WHERE d.project_id = :project_id
              AND {tenant_predicate_sql("d")}
              AND {_decision_type_scope_sql("d")}
              AND d.status = 'accepted'
              AND NOT (
                    d.source_kind = ANY(:contract_source_kinds)
                    OR d.resolution_run_id IS NOT NULL
                    OR EXISTS (
                        SELECT 1
                        FROM entity_resolution_candidates c
                        WHERE c.decision_id = d.id
                          AND c.contract_id IS NOT NULL
                    )
              )
              AND (
                    NOT d.protected
                    OR :entity_type = ANY(:person_like_types)
              )
            ORDER BY d.updated_at DESC, d.id ASC
            LIMIT :sample_size
            """
        ),
        {
            **base_params(project),
            "entity_type": entity_type,
            "contract_source_kinds": list(CONTRACT_BACKED_ACCEPTED_SOURCE_KINDS),
            "person_like_types": list(PERSON_LIKE_ENTITY_TYPES),
            "sample_size": max(0, sample_size),
        },
    ).all()
    return [
        {
            "decision_id": str(row.id),
            "source_kind": str(row.source_kind),
            "evidence_label": str(row.evidence_label),
            "evidence_value": str(row.evidence_value),
            "protected": bool(row.protected),
            "source_name": row.source_name,
            "candidate_name": row.candidate_name,
            "same_normalized_name": bool(row.same_normalized_name),
        }
        for row in rows
    ]


__all__ = [
    "CONTRACT_BACKED_ACCEPTED_SOURCE_KINDS",
    "PERSON_LIKE_ENTITY_TYPES",
    "decision_quality_by_entity_type",
]
