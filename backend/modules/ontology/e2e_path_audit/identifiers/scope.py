"""Project-scoped identifier-claim staging for ontology path audits."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.core.network.projections.sql.signatures import _transaction_is_read_only
from backend.models.projects.projects import Project
from backend.modules.ontology.e2e_path_audit.identifiers.claims import (
    identifier_claim_namespace_rows,
)
from backend.modules.ontology.e2e_path_audit.shared import (
    jsonb_locator_present_sql,
    one,
    row_dict,
    rows,
    tenant_predicate_sql,
)
from backend.modules.ontology.identifier_claims.archive_cleanup import (
    archived_identifier_claim_health,
)
from backend.modules.ontology.identity_resolution.revisions.revision_sql import (
    effective_revision_membership_cte,
)
from backend.modules.ontology.identity_resolution.revisions.revisions import (
    active_entity_graph_revision_id,
)

_TEMP_IDENTIFIER_CLAIMS = "tmp_entity_projection_identifier_claims"
IDENTIFIER_CLAIM_SCOPE_TABLE = _TEMP_IDENTIFIER_CLAIMS


def stage_identifier_claims_if_writable(session: Session, project: Project) -> bool:
    if _transaction_is_read_only(session):
        return False
    _stage_identifier_claims(session, project)
    return True


def identifier_claim_namespace_rows_for_scope(
    session: Session,
    project: Project,
    *,
    limit: int,
    staged: bool,
) -> list[dict[str, Any]]:
    if not staged:
        return identifier_claim_namespace_rows(session, project, limit=limit)
    claim_rows = rows(
        session,
        f"""
        SELECT
            entity_type_name AS entity_type,
            namespace_name AS namespace,
            count(*) FILTER (
                WHERE entity_bound AND NOT entity_archived AND NOT revision_covered
            )::bigint AS active_claims,
            count(DISTINCT entity_id) FILTER (
                WHERE entity_bound AND NOT entity_archived AND NOT revision_covered
            )::bigint AS claimed_entities,
            count(*) FILTER (
                WHERE entity_bound
                  AND NOT entity_archived
                  AND NOT revision_covered
                  AND source_located
            )::bigint AS source_located
        FROM {_TEMP_IDENTIFIER_CLAIMS}
        WHERE entity_bound
        GROUP BY entity_type_name, namespace_name
        ORDER BY active_claims DESC, entity_type ASC, namespace ASC
        LIMIT :limit
        """,
        project,
        {"limit": limit},
    )
    return [row_dict(row) for row in claim_rows]


def archived_identifier_claim_health_for_scope(
    session: Session,
    *,
    project: Project,
    limit: int,
    staged: bool,
) -> dict[str, Any]:
    if not staged:
        return archived_identifier_claim_health(session, project=project, limit=limit)
    summary = row_dict(
        one(
            session,
            f"""
            SELECT
                count(*)::bigint AS archived_entity_claims,
                count(DISTINCT entity_id)::bigint AS archived_entities,
                count(*) FILTER (
                    WHERE revision_covered
                )::bigint AS revision_covered_claims,
                count(DISTINCT entity_id) FILTER (
                    WHERE revision_covered
                )::bigint AS revision_covered_entities,
                count(*) FILTER (
                    WHERE NOT revision_covered
                )::bigint AS revision_uncovered_claims,
                count(DISTINCT entity_id) FILTER (
                    WHERE NOT revision_covered
                )::bigint AS revision_uncovered_entities
            FROM {_TEMP_IDENTIFIER_CLAIMS}
            WHERE entity_bound AND entity_archived
            """,
            project,
        )
    )
    top = rows(
        session,
        f"""
        SELECT
            entity_type_name AS entity_type,
            namespace_name AS namespace,
            count(*)::bigint AS archived_entity_claims,
            count(DISTINCT entity_id)::bigint AS archived_entities,
            count(*) FILTER (
                WHERE revision_covered
            )::bigint AS revision_covered_claims,
            count(*) FILTER (
                WHERE NOT revision_covered
            )::bigint AS revision_uncovered_claims
        FROM {_TEMP_IDENTIFIER_CLAIMS}
        WHERE entity_bound AND entity_archived
        GROUP BY entity_type_name, namespace_name
        ORDER BY revision_uncovered_claims DESC, archived_entity_claims DESC,
                 entity_type ASC, namespace ASC
        LIMIT :limit
        """,
        project,
        {"limit": limit},
    )
    return {
        "summary": summary,
        "top": [row_dict(row) for row in top],
    }


def unbound_identifier_claims_for_scope(
    session: Session,
    project: Project,
    *,
    limit: int,
    staged: bool,
) -> list[Any]:
    if staged:
        return rows(
            session,
            f"""
            SELECT
                entity_type_name AS entity_type,
                namespace_name AS namespace,
                count(*)::bigint AS unbound_claims,
                count(*) FILTER (
                    WHERE entity_id IS NOT NULL
                )::bigint AS missing_entity_rows,
                count(*) FILTER (
                    WHERE entity_id IS NULL
                )::bigint AS null_entity_references
            FROM {_TEMP_IDENTIFIER_CLAIMS}
            WHERE NOT entity_bound
            GROUP BY entity_type_name, namespace_name
            ORDER BY unbound_claims DESC, entity_type ASC, namespace ASC
            LIMIT :limit
            """,
            project,
            {"limit": limit},
        )
    return rows(
        session,
        f"""
        SELECT
            c.entity_type_name AS entity_type,
            c.namespace_name AS namespace,
            count(*)::bigint AS unbound_claims,
            count(*) FILTER (WHERE c.entity_id IS NOT NULL)::bigint AS missing_entity_rows,
            count(*) FILTER (WHERE c.entity_id IS NULL)::bigint AS null_entity_references
        FROM entity_identifier_claims c
        LEFT JOIN entities e ON e.id = c.entity_id
         AND e.project_id = c.project_id
         AND ((e.tenant_id IS NULL AND c.tenant_id IS NULL) OR e.tenant_id = c.tenant_id)
        WHERE c.project_id = :project_id
          AND {tenant_predicate_sql("c")}
          AND c.revoked_at IS NULL
          AND (c.entity_id IS NULL OR e.id IS NULL)
        GROUP BY c.entity_type_name, c.namespace_name
        ORDER BY unbound_claims DESC, entity_type ASC, namespace ASC
        LIMIT :limit
        """,
        project,
        {"limit": limit},
    )


def _stage_identifier_claims(session: Session, project: Project) -> None:
    active_revision_id = active_entity_graph_revision_id(session, project_id=project.id)
    session.execute(text(f"DROP TABLE IF EXISTS {_TEMP_IDENTIFIER_CLAIMS}"))
    session.execute(
        text(_stage_identifier_claims_sql(active_revision_id=active_revision_id)),
        {
            "project_id": project.id,
            "tenant_id": project.tenant_id,
            "active_revision_id": active_revision_id,
        },
    )
    session.execute(
        text(
            f"""
            CREATE INDEX {_TEMP_IDENTIFIER_CLAIMS}_type_ns_idx
            ON {_TEMP_IDENTIFIER_CLAIMS} (entity_type_name, namespace_name)
            """
        )
    )
    session.execute(
        text(
            f"""
            CREATE INDEX {_TEMP_IDENTIFIER_CLAIMS}_entity_idx
            ON {_TEMP_IDENTIFIER_CLAIMS} (entity_id)
            """
        )
    )
    session.execute(text(f"ANALYZE {_TEMP_IDENTIFIER_CLAIMS}"))


def _stage_identifier_claims_sql(
    *,
    active_revision_id: uuid.UUID | None,
) -> str:
    if active_revision_id is None:
        return f"""
            CREATE TEMP TABLE {_TEMP_IDENTIFIER_CLAIMS}
            ON COMMIT DROP
            AS
            WITH project_claims AS MATERIALIZED (
                {_project_claims_select_sql()}
            )
            SELECT
                claim_id,
                entity_id,
                entity_type_name,
                namespace_name,
                normalized_value,
                source_located,
                entity_bound,
                entity_archived,
                false AS revision_covered
            FROM project_claims
        """
    return f"""
        CREATE TEMP TABLE {_TEMP_IDENTIFIER_CLAIMS}
        ON COMMIT DROP
        AS
        WITH RECURSIVE
        {effective_revision_membership_cte(include_self_overrides=False)},
        project_claims AS MATERIALIZED (
            {_project_claims_select_sql()}
        )
        SELECT
            project_claims.claim_id,
            project_claims.entity_id,
            project_claims.entity_type_name,
            project_claims.namespace_name,
            project_claims.normalized_value,
            project_claims.source_located,
            project_claims.entity_bound,
            project_claims.entity_archived,
            membership.member_entity_id IS NOT NULL AS revision_covered
        FROM project_claims
        LEFT JOIN effective_revision_memberships membership
          ON membership.member_entity_id = project_claims.entity_id
    """


def _project_claims_select_sql() -> str:
    return f"""
        SELECT
            c.id AS claim_id,
            c.entity_id,
            c.entity_type_name,
            c.namespace_name,
            c.normalized_value,
            {jsonb_locator_present_sql("c.source_locator")} AS source_located,
            e.id IS NOT NULL AS entity_bound,
            e.archived_at IS NOT NULL AS entity_archived
        FROM entity_identifier_claims c
        LEFT JOIN entities e ON e.id = c.entity_id
         AND e.project_id = c.project_id
         AND ((e.tenant_id IS NULL AND c.tenant_id IS NULL)
              OR e.tenant_id = c.tenant_id)
        WHERE c.project_id = :project_id
          AND {tenant_predicate_sql("c")}
          AND c.revoked_at IS NULL
    """


__all__ = [
    "archived_identifier_claim_health_for_scope",
    "IDENTIFIER_CLAIM_SCOPE_TABLE",
    "identifier_claim_namespace_rows_for_scope",
    "stage_identifier_claims_if_writable",
    "unbound_identifier_claims_for_scope",
]
