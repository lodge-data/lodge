"""Entity projection collectors for ontology path audits."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.core.network.projections.sql.signatures import _transaction_is_read_only
from backend.models.projects.projects import Project
from backend.modules.ontology.e2e_path_audit.identifiers.scope import (
    archived_identifier_claim_health_for_scope,
    identifier_claim_namespace_rows_for_scope,
    stage_identifier_claims_if_writable,
    unbound_identifier_claims_for_scope,
)
from backend.modules.ontology.e2e_path_audit.shared import (
    jsonb_locator_present_sql,
    one,
    row_dict,
    rows,
    tenant_predicate_sql,
)
from backend.modules.ontology.identifier_claims.locator_repair import (
    missing_identifier_claim_locator_health,
)

_TEMP_TABULAR_ENTITIES = "tmp_entity_projection_tabular_entities"


def entity_projection_payload(
    session: Session,
    project: Project,
    *,
    limit: int,
) -> dict[str, Any]:
    stage_timings: dict[str, float] = {}
    entity_counts = _timed(
        stage_timings,
        "entities_by_type",
        lambda: _entity_counts(session, project, limit=limit),
    )
    contribution_counts = _timed(
        stage_timings,
        "source_entity_contributions",
        lambda: _contribution_counts(session, project, limit=limit),
    )
    tabular = _timed(
        stage_timings,
        "tabular_contributions",
        lambda: _tabular_contribution_counts(session, project),
    )
    tabular_entity_lineage = _timed(
        stage_timings,
        "tabular_entity_lineage",
        lambda: _tabular_entity_lineage(session, project),
    )
    staged_identifier_claims = _timed(
        stage_timings,
        "stage_identifier_claims",
        lambda: stage_identifier_claims_if_writable(session, project),
    )
    identifier_claims = _timed(
        stage_timings,
        "identifier_claims_by_namespace",
        lambda: identifier_claim_namespace_rows_for_scope(
            session,
            project,
            limit=limit,
            staged=staged_identifier_claims,
        ),
    )
    archived_identifier_claims = _timed(
        stage_timings,
        "archived_entity_identifier_claims",
        lambda: archived_identifier_claim_health_for_scope(
            session,
            project=project,
            limit=limit,
            staged=staged_identifier_claims,
        ),
    )
    missing_identifier_claim_locators = _timed(
        stage_timings,
        "missing_identifier_claim_source_locators",
        lambda: missing_identifier_claim_locator_health(
            session,
            project=project,
            limit=limit,
        ),
    )
    unbound_identifier_claims = _timed(
        stage_timings,
        "unbound_identifier_claims",
        lambda: unbound_identifier_claims_for_scope(
            session,
            project,
            limit=limit,
            staged=staged_identifier_claims,
        ),
    )
    return {
        "entities_by_type": [row_dict(row) for row in entity_counts],
        "source_entity_contributions": [row_dict(row) for row in contribution_counts],
        "tabular_contributions": row_dict(tabular),
        "tabular_entity_lineage": row_dict(tabular_entity_lineage),
        "identifier_claims_by_namespace": identifier_claims,
        "archived_entity_identifier_claims": archived_identifier_claims["summary"],
        "archived_entity_identifier_claims_top": archived_identifier_claims["top"],
        "missing_identifier_claim_source_locators": missing_identifier_claim_locators[
            "summary"
        ],
        "missing_identifier_claim_source_locators_top": missing_identifier_claim_locators[
            "top"
        ],
        "unbound_identifier_claims_top": [
            row_dict(row) for row in unbound_identifier_claims
        ],
        "stage_timings_sec": stage_timings,
    }


def _entity_counts(session: Session, project: Project, *, limit: int) -> list[Any]:
    return rows(
        session,
        f"""
        SELECT entity_type, count(*)::bigint AS entities
        FROM entities e
        WHERE e.project_id = :project_id
          AND {tenant_predicate_sql("e")}
          AND e.archived_at IS NULL
        GROUP BY entity_type
        ORDER BY entities DESC, entity_type ASC
        LIMIT :limit
        """,
        project,
        {"limit": limit},
    )


def _contribution_counts(session: Session, project: Project, *, limit: int) -> list[Any]:
    return rows(
        session,
        f"""
        SELECT
            source_asset_kind,
            extractor_id,
            entity_type,
            status,
            count(*)::bigint AS contributions,
            count(*) FILTER (WHERE canonical_entity_id IS NOT NULL)::bigint AS bound_contributions,
            count(*) FILTER (
                WHERE {jsonb_locator_present_sql("evidence_locator")}
            )::bigint AS evidence_located
        FROM ontology_entity_contributions c
        WHERE c.project_id = :project_id
          AND {tenant_predicate_sql("c")}
        GROUP BY source_asset_kind, extractor_id, entity_type, status
        ORDER BY contributions DESC, source_asset_kind ASC, entity_type ASC
        LIMIT :limit
        """,
        project,
        {"limit": limit},
    )


def _tabular_contribution_counts(session: Session, project: Project) -> Any:
    return one(
        session,
        f"""
        SELECT
            count(*)::bigint AS row_contributions,
            count(*) FILTER (WHERE entity_id IS NOT NULL)::bigint AS entity_contributions,
            count(*) FILTER (
                WHERE relationship_id IS NOT NULL
            )::bigint AS relationship_contributions,
            count(*) FILTER (WHERE error IS NOT NULL)::bigint AS errored_contributions
        FROM entity_tabular_contributions c
        WHERE c.project_id = :project_id
          AND {tenant_predicate_sql("c")}
        """,
        project,
    )


def _tabular_entity_lineage(session: Session, project: Project) -> Any:
    if _transaction_is_read_only(session):
        return _tabular_entity_lineage_cte(session, project)
    _stage_active_tabular_entities(session, project)
    return _tabular_entity_lineage_staged(session, project)


def _tabular_entity_lineage_cte(session: Session, project: Project) -> Any:
    return one(
        session,
        f"""
        WITH active_tabular_entities AS (
            SELECT e.id, e.tenant_id, e.source_asset_id
            FROM entities e
            WHERE e.project_id = :project_id
              AND {tenant_predicate_sql("e")}
              AND e.archived_at IS NULL
              AND e.source_asset_kind = 'datatable'
              AND e.source_asset_id IS NOT NULL
        ),
        lineage AS (
            SELECT
                e.id AS entity_id,
                count(edge.id)::bigint AS lineage_edges,
                count(edge.id) FILTER (
                    WHERE {jsonb_locator_present_sql("edge.locator")}
                )::bigint AS located_lineage_edges
            FROM active_tabular_entities e
            LEFT JOIN asset_edges edge
              ON edge.upstream_kind = 'datatable'
             AND edge.upstream_id = e.source_asset_id
             AND edge.downstream_kind = 'entity'
             AND edge.downstream_id = e.id
             AND edge.edge_type = 'produces'
             AND ((edge.tenant_id IS NULL AND e.tenant_id IS NULL) OR edge.tenant_id = e.tenant_id)
            GROUP BY e.id
        )
        SELECT
            count(*)::bigint AS active_tabular_entities,
            count(*) FILTER (WHERE lineage_edges > 0)::bigint AS entities_with_source_lineage,
            count(*) FILTER (WHERE lineage_edges = 0)::bigint AS entities_missing_source_lineage,
            count(*) FILTER (
                WHERE located_lineage_edges > 0
            )::bigint AS entities_with_located_lineage
        FROM lineage
        """,
        project,
    )


def _stage_active_tabular_entities(session: Session, project: Project) -> None:
    session.execute(text(f"DROP TABLE IF EXISTS {_TEMP_TABULAR_ENTITIES}"))
    session.execute(
        text(
            f"""
            CREATE TEMP TABLE {_TEMP_TABULAR_ENTITIES}
            ON COMMIT DROP
            AS
            SELECT e.id, e.tenant_id, e.source_asset_id
            FROM entities e
            WHERE e.project_id = :project_id
              AND {tenant_predicate_sql("e")}
              AND e.archived_at IS NULL
              AND e.source_asset_kind = 'datatable'
              AND e.source_asset_id IS NOT NULL
            """
        ),
        {"project_id": project.id, "tenant_id": project.tenant_id},
    )
    session.execute(
        text(
            """
            CREATE UNIQUE INDEX tmp_entity_projection_tabular_entities_pk
            ON tmp_entity_projection_tabular_entities (id)
            """
        )
    )
    session.execute(
        text(
            """
            CREATE INDEX tmp_entity_projection_tabular_entities_source_idx
            ON tmp_entity_projection_tabular_entities (source_asset_id, tenant_id)
            """
        )
    )
    session.execute(text(f"ANALYZE {_TEMP_TABULAR_ENTITIES}"))


def _tabular_entity_lineage_staged(session: Session, project: Project) -> Any:
    return one(
        session,
        f"""
        WITH lineage AS (
            SELECT
                e.id AS entity_id,
                count(edge.id)::bigint AS lineage_edges,
                count(edge.id) FILTER (
                    WHERE {jsonb_locator_present_sql("edge.locator")}
                )::bigint AS located_lineage_edges
            FROM {_TEMP_TABULAR_ENTITIES} e
            LEFT JOIN asset_edges edge
              ON edge.upstream_kind = 'datatable'
             AND edge.upstream_id = e.source_asset_id
             AND edge.downstream_kind = 'entity'
             AND edge.downstream_id = e.id
             AND edge.edge_type = 'produces'
             AND ((edge.tenant_id IS NULL AND e.tenant_id IS NULL) OR edge.tenant_id = e.tenant_id)
            GROUP BY e.id
        )
        SELECT
            count(*)::bigint AS active_tabular_entities,
            count(*) FILTER (WHERE lineage_edges > 0)::bigint AS entities_with_source_lineage,
            count(*) FILTER (WHERE lineage_edges = 0)::bigint AS entities_missing_source_lineage,
            count(*) FILTER (
                WHERE located_lineage_edges > 0
            )::bigint AS entities_with_located_lineage
        FROM lineage
        """,
        project,
    )


def _timed(
    stage_timings: dict[str, float],
    stage_name: str,
    operation: Callable[[], Any],
) -> Any:
    started = time.perf_counter()
    try:
        return operation()
    finally:
        stage_timings[stage_name] = round(time.perf_counter() - started, 3)


__all__ = ["entity_projection_payload"]
