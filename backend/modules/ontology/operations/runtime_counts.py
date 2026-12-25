"""Aggregate counts for the operations runtime type rail."""

import uuid
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility import branch_owned_sql, main_owned_sql
from backend.models.knowledge.ontology_operations import (
    OPEN_RUN_STATUSES,
    REVIEW_PENDING_RUN_STATUSES,
)
from backend.models.projects.projects import Project
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.active_revision_access import active_entity_graph_revision_id
from backend.modules.ontology.identity_resolution.revisions.revision_sql import (
    effective_revision_membership_cte,
)
from backend.modules.permissions.data_access.operation_gate import operation_admitted_sql


def _main_or_current_branch_sql(alias: str, table: str) -> str:
    branch = branch_owned_sql(alias, param="current_project_branch_id", table=table)
    return f"({main_owned_sql(alias, table=table)} OR {branch})"


_UNSET: Any = object()


def runtime_type_counts(
    session: Session,
    *,
    project: Project,
    entity_types: list[str],
    active_revision_id: Any = _UNSET,
) -> dict[str, dict[str, int]]:
    """Count every visible runtime object and its open operations by type.

    Counts only records row-level security lets the caller read and that the
    ``aggregate`` operation admits; an empty visible set counts nothing.
    """
    if not entity_types:
        return {}
    resolved_revision_id: uuid.UUID | None = (
        active_entity_graph_revision_id(session, project_id=project.id)
        if active_revision_id is _UNSET
        else active_revision_id
    )
    active_revision_id = resolved_revision_id
    revision_cte = (
        f"WITH RECURSIVE {effective_revision_membership_cte(include_self_overrides=True)},"
        if active_revision_id is not None
        else "WITH"
    )
    revision_join = (
        "LEFT JOIN effective_revision_memberships membership "
        "ON membership.member_entity_id = entity_row.id"
        if active_revision_id is not None
        else ""
    )
    revision_filter = (
        "AND membership.member_entity_id IS NULL" if active_revision_id is not None else ""
    )
    # A run on a merged-away entity counts for its survivor when the member may
    # fold onto it (no record requirement of its own, or the survivor's exact
    # one): the runtime page shows the survivor those runs, so the rail does too.
    run_target_join = (
        """LEFT JOIN effective_revision_memberships fold
                  ON fold.member_entity_id = operation_run.target_entity_id
                 AND fold.canonical_entity_id <> fold.member_entity_id
                LEFT JOIN entities fold_member ON fold_member.id = fold.member_entity_id
                LEFT JOIN entities fold_survivor ON fold_survivor.id = fold.canonical_entity_id"""
        if active_revision_id is not None
        else ""
    )
    run_target_id = (
        """CASE WHEN fold.member_entity_id IS NOT NULL
                        AND (fold_member.access_tuple_id IS NULL
                             OR fold_member.access_tuple_id = fold_survivor.access_tuple_id)
                       THEN fold.canonical_entity_id
                       ELSE operation_run.target_entity_id END"""
        if active_revision_id is not None
        else "operation_run.target_entity_id"
    )
    params: dict[str, object] = {
        "project_id": project.id,
        "tenant_id": project.tenant_id,
        "entity_types": entity_types,
        "open_statuses": list(OPEN_RUN_STATUSES),
        "review_statuses": list(REVIEW_PENDING_RUN_STATUSES),
        "current_project_branch_id": current_project_branch_id(),
        "active_revision_id": active_revision_id,
    }
    aggregate_guard, aggregate_params = operation_admitted_sql(
        kind=AssetKind.ENTITY,
        id_sql="entity_row.id",
        candidate_ids_sql=(
            "SELECT id FROM entities WHERE project_id=:project_id "
            "AND entity_type=ANY(CAST(:entity_types AS text[])) AND archived_at IS NULL"
        ),
        operation="aggregate",
        prefix="runtime_count_operation",
    )
    params.update(aggregate_params)
    run_guard, run_params = operation_admitted_sql(
        kind=AssetKind.ONTOLOGY_OPERATION,
        id_sql="operation_run.id",
        candidate_ids_sql="SELECT id FROM runtime_runs",
        operation="aggregate",
        prefix="runtime_run_count_operation",
    )
    params.update(run_params)
    rows = session.execute(
        text(
            f"""
            {revision_cte}
            runtime_entities AS MATERIALIZED (
                SELECT entity_row.id, entity_row.entity_type
                FROM entities entity_row
                {revision_join}
                WHERE entity_row.project_id = :project_id
                  AND entity_row.archived_at IS NULL
                  AND entity_row.entity_type = ANY(CAST(:entity_types AS text[]))
                  AND ((:tenant_id IS NULL AND entity_row.tenant_id IS NULL)
                       OR entity_row.tenant_id = :tenant_id)
                  AND {_main_or_current_branch_sql("entity_row", "entities")}
                  {revision_filter}
                  AND {aggregate_guard}
            ), runtime_runs AS MATERIALIZED (
                SELECT operation_run.id, {run_target_id} AS target_entity_id,
                       operation_run.status
                FROM ontology_operation_runs operation_run
                {run_target_join}
                WHERE operation_run.project_id = :project_id
                  AND operation_run.status = ANY(CAST(:open_statuses AS text[]))
                  AND ((:tenant_id IS NULL AND operation_run.tenant_id IS NULL)
                       OR operation_run.tenant_id = :tenant_id)
                  AND {_main_or_current_branch_sql("operation_run", "ontology_operation_runs")}
            ), entity_counts AS (
                SELECT entity_row.entity_type, COUNT(*) AS loaded_count
                FROM runtime_entities entity_row
                GROUP BY entity_row.entity_type
            ), run_counts AS (
                SELECT
                    entity_row.entity_type,
                    COUNT(operation_run.id) FILTER (
                        WHERE operation_run.status = ANY(CAST(:open_statuses AS text[]))
                    ) AS open_count,
                    COUNT(operation_run.id) FILTER (
                        WHERE operation_run.status = ANY(CAST(:review_statuses AS text[]))
                    ) AS pending_count
                FROM runtime_runs operation_run
                JOIN runtime_entities entity_row
                  ON entity_row.id = operation_run.target_entity_id
                WHERE {run_guard}
                GROUP BY entity_row.entity_type
            )
            SELECT
                entity_counts.entity_type,
                entity_counts.loaded_count,
                COALESCE(run_counts.open_count, 0) AS open_count,
                COALESCE(run_counts.pending_count, 0) AS pending_count
            FROM entity_counts
            LEFT JOIN run_counts
              ON run_counts.entity_type = entity_counts.entity_type
            """
        ),
        params,
    ).all()
    return {
        entity_type: {
            "loaded": int(loaded_count or 0),
            "open": int(open_count or 0),
            "pending": int(pending_count or 0),
        }
        for entity_type, loaded_count, open_count, pending_count in rows
    }
