"""Cleanup helpers for identifier claims attached to archived entities."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.models.base import utcnow
from backend.models.projects.projects import Project
from backend.modules.ontology.e2e_path_audit.shared import row_dict, rows
from backend.modules.ontology.identity_resolution.revisions.revision_sql import (
    effective_revision_membership_cte,
)
from backend.modules.ontology.identity_resolution.revisions.revisions import (
    active_entity_graph_revision_id,
)


def archived_identifier_claim_health(
    session: Session,
    *,
    project: Project,
    limit: int,
) -> dict[str, Any]:
    """Summarize unrevoked identifier claims attached to archived entities."""

    active_revision_id = active_entity_graph_revision_id(session, project_id=project.id)
    summary = row_dict(
        session.execute(
            text(
                _archived_identifier_claim_summary_sql(
                    active_revision_id=active_revision_id
                )
            ),
            {
                "project_id": project.id,
                "tenant_id": project.tenant_id,
                "active_revision_id": active_revision_id,
            },
        )
        .mappings()
        .one()
    )
    top_rows = rows(
        session,
        _archived_identifier_claim_top_sql(active_revision_id=active_revision_id),
        project,
        {
            "limit": limit,
            "active_revision_id": active_revision_id,
        },
    )
    return {
        "summary": summary,
        "top": [row_dict(row) for row in top_rows],
    }


def revoke_archived_uncovered_identifier_claims_for_project(
    session: Session,
    *,
    project: Project,
    actor_id: uuid.UUID | None,
) -> int:
    """Revoke archived-entity claims that are outside the active revision chain."""

    active_revision_id = active_entity_graph_revision_id(session, project_id=project.id)
    revoked_at = utcnow()
    result = session.execute(
        text(
            _revoke_archived_uncovered_identifier_claims_sql(
                active_revision_id=active_revision_id
            )
        ),
        {
            "project_id": project.id,
            "tenant_id": project.tenant_id,
            "active_revision_id": active_revision_id,
            "actor_id": actor_id,
            "revoked_at": revoked_at,
        },
    )
    return len(result.fetchall())


def _archived_identifier_claim_summary_sql(
    *,
    active_revision_id: uuid.UUID | None,
) -> str:
    return f"""
        {_archived_claims_with_optional_revision_ctes(active_revision_id=active_revision_id)}
        SELECT
            count(*)::bigint AS archived_entity_claims,
            count(DISTINCT entity_id)::bigint AS archived_entities,
            count(*) FILTER (WHERE revision_covered)::bigint AS revision_covered_claims,
            count(DISTINCT entity_id) FILTER (
                WHERE revision_covered
            )::bigint AS revision_covered_entities,
            count(*) FILTER (WHERE NOT revision_covered)::bigint AS revision_uncovered_claims,
            count(DISTINCT entity_id) FILTER (
                WHERE NOT revision_covered
            )::bigint AS revision_uncovered_entities
        FROM archived_claims_with_revision
    """


def _archived_identifier_claim_top_sql(
    *,
    active_revision_id: uuid.UUID | None,
) -> str:
    return f"""
        {_archived_claims_with_optional_revision_ctes(active_revision_id=active_revision_id)}
        SELECT
            entity_type_name AS entity_type,
            namespace_name AS namespace,
            count(*)::bigint AS archived_entity_claims,
            count(DISTINCT entity_id)::bigint AS archived_entities,
            count(*) FILTER (WHERE revision_covered)::bigint AS revision_covered_claims,
            count(*) FILTER (WHERE NOT revision_covered)::bigint AS revision_uncovered_claims
        FROM archived_claims_with_revision
        GROUP BY entity_type_name, namespace_name
        ORDER BY revision_uncovered_claims DESC, archived_entity_claims DESC,
                 entity_type ASC, namespace ASC
        LIMIT :limit
    """


def _revoke_archived_uncovered_identifier_claims_sql(
    *,
    active_revision_id: uuid.UUID | None,
) -> str:
    return f"""
        {_archived_claims_with_optional_revision_ctes(active_revision_id=active_revision_id)}
        UPDATE entity_identifier_claims claim
           SET revoked_at = :revoked_at,
               revoked_by = :actor_id,
               updated_at = :revoked_at,
               metadata_json = coalesce(claim.metadata_json, '{{}}'::jsonb)
                   || jsonb_build_object(
                       'revoked_reason',
                       'archived_entity_outside_active_revision',
                       'archived_entity_claim_cleanup',
                       jsonb_build_object(
                           'active_revision_id',
                           CAST(:active_revision_id AS text),
                           'revoked_at',
                           CAST(:revoked_at AS text)
                       )
                   )
        WHERE claim.id IN (
            SELECT claim_id
            FROM archived_claims_with_revision
            WHERE NOT revision_covered
        )
        RETURNING claim.id
    """


def _archived_claims_with_optional_revision_ctes(
    *,
    active_revision_id: uuid.UUID | None,
) -> str:
    archived_claims = """
        archived_claims AS MATERIALIZED (
            SELECT
                c.id AS claim_id,
                c.entity_id,
                c.entity_type_name,
                c.namespace_name
            FROM entity_identifier_claims c
            JOIN entities e ON e.id = c.entity_id
             AND e.project_id = c.project_id
             AND ((e.tenant_id IS NULL AND c.tenant_id IS NULL) OR e.tenant_id = c.tenant_id)
            WHERE c.project_id = :project_id
              AND ((:tenant_id IS NULL AND c.tenant_id IS NULL) OR c.tenant_id = :tenant_id)
              AND c.revoked_at IS NULL
              AND e.archived_at IS NOT NULL
        )
    """
    if active_revision_id is None:
        return f"""
            WITH {archived_claims},
            archived_claims_with_revision AS (
                SELECT *, false AS revision_covered
                FROM archived_claims
            )
        """
    return f"""
        WITH RECURSIVE
        {effective_revision_membership_cte(include_self_overrides=False)},
        {archived_claims},
        archived_claims_with_revision AS (
            SELECT
                archived_claims.*,
                membership.member_entity_id IS NOT NULL AS revision_covered
            FROM archived_claims
            LEFT JOIN effective_revision_memberships membership
              ON membership.member_entity_id = archived_claims.entity_id
        )
    """


__all__ = [
    "archived_identifier_claim_health",
    "revoke_archived_uncovered_identifier_claims_for_project",
]
