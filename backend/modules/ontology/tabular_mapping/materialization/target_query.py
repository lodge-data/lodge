"""Cancellation-aware execution for long relationship target queries."""

from __future__ import annotations

import re
import threading
import uuid
from collections.abc import Callable
from typing import Any, TypeVar

from sqlalchemy import text
from sqlalchemy.sql.elements import TextClause
from sqlmodel import Session

from backend.core.db.row_security_joins import row_security_join
from backend.core.ontology.branch_scope import branch_scope_sql_params, current_project_branch_id
from backend.core.ontology.branch_visibility import branch_owned_sql, main_owned_sql
from backend.modules.ontology.active_revision_access import active_entity_graph_revision_id
from backend.modules.ontology.identity_resolution.revisions.revision_sql import (
    effective_revision_membership_cte,
)
from backend.modules.ontology.tabular_mapping.materialization.target_scope import (
    target_entity_scope_sql,
)

_CANCEL_POLL_SECONDS = 5.0
_TEMP_TARGET_KEY_TABLE = re.compile(r"tmp_tabular_target_row_keys_[0-9a-f]{32}")
_T = TypeVar("_T")


def relationship_target_endpoint_query(
    *,
    tenant_id: uuid.UUID | None,
    temporary_key_table: str | None = None,
    readable_tuple_ids: frozenset[uuid.UUID] | None = None,
) -> TextClause:
    """Resolve the newest valid endpoint with one bounded probe per row key.

    ``DISTINCT ON`` made PostgreSQL join and globally sort every historical
    contribution matching a target mapping.  This query drives from the
    requested key set instead.  Each lateral arm can stop at the first valid
    contribution in exact branch scope, so work is proportional to requested
    keys rather than the target mapping's complete history.

    ``:mapping_ids`` is ``target_mapping_version_ids``: the target mapping and
    the superseded versions whose entities it reuses.

    A resolution merge archives the member entity and leaves its contribution
    rows in place, so a contribution can name an archived member. Such a row
    resolves to the member's canonical entity in ``:active_revision_id``
    (``target_query_params``); without that step every relationship to a
    merged entity came back unresolved, and a rerun dropped links that were
    written before the merge.

    ``readable_tuple_ids`` restricts a target of another project to the entities
    the run's people may read (``foreign_target_access``): one with no access
    requirement or one whose tuple is in the set, bound by
    ``target_access_params``. ``None``, for the mapping's own project, adds nothing.
    """

    if temporary_key_table is None:
        requested_rows = "SELECT unnest(CAST(:row_keys AS text[])) AS row_key"
    else:
        if _TEMP_TARGET_KEY_TABLE.fullmatch(temporary_key_table) is None:
            raise ValueError("invalid relationship target key table")
        requested_rows = f"SELECT row_key FROM {temporary_key_table}"

    tenant_predicate = (
        "{alias}.tenant_id IS NULL" if tenant_id is None else "{alias}.tenant_id = :tenant_id"
    )

    contributed_entity_join = row_security_join(
        "entities",
        "contributed_entity",
        "candidate_branch_change.resource_id, contribution.entity_id",
    )
    candidate_entity_join = row_security_join(
        "entities",
        "candidate_entity",
        "canonical_branch_change.resource_id, merged.canonical_entity_id, contributed_entity.id",
    )

    # The newest endpoint is chosen first and then must be readable: a restricted
    # newest record leaves the row unresolved rather than matching an older one.
    restricted = readable_tuple_ids is not None
    access_column = ", candidate_entity.access_tuple_id AS entity_access_tuple_id"

    branch_id = current_project_branch_id()
    # Branch working copies replace Main entities only while a branch is
    # selected; on Main the replacement joins are constant-false.
    branch_selected = "FALSE" if branch_id is None else "TRUE"

    def candidate(scope_predicate: str) -> str:
        return f"""
            SELECT
                candidate_entity.id AS entity_id,
                candidate_entity.project_id AS entity_project_id,
                candidate_entity.tenant_id AS entity_tenant_id
                {access_column if restricted else ""}
            FROM entity_tabular_contributions contribution
            LEFT JOIN project_branch_changes candidate_branch_change
              ON {branch_selected}
             AND candidate_branch_change.branch_id = :current_project_branch_id
             AND candidate_branch_change.resource_kind = 'entity'
             AND candidate_branch_change.logical_resource_id = contribution.entity_id
            {contributed_entity_join}
            -- The effective set holds one row per member, so LIMIT 1 needs no order.
            LEFT JOIN LATERAL (
                SELECT membership.canonical_entity_id
                FROM effective_revision_memberships membership
                WHERE contributed_entity.archived_at IS NOT NULL
                  AND membership.member_entity_id = contribution.entity_id
                LIMIT 1
            ) merged ON TRUE
            LEFT JOIN project_branch_changes canonical_branch_change
              ON {branch_selected}
             AND canonical_branch_change.branch_id = :current_project_branch_id
             AND canonical_branch_change.resource_kind = 'entity'
             AND canonical_branch_change.logical_resource_id = merged.canonical_entity_id
            {candidate_entity_join}
            WHERE {tenant_predicate.format(alias="contribution")}
              AND contribution.mapping_id = ANY(CAST(:mapping_ids AS uuid[]))
              AND contribution.row_key = requested.row_key
              AND contribution.datatable_id = :datatable_id
              AND contribution.project_id = :project_id
              AND contribution.relationship_id IS NULL
              AND contribution.entity_id IS NOT NULL
              AND {scope_predicate}
              AND candidate_entity.entity_type = :entity_type
              AND candidate_entity.project_id = :project_id
              AND {tenant_predicate.format(alias="candidate_entity")}
              AND {target_entity_scope_sql("candidate_entity")}
            ORDER BY contribution.updated_at DESC, contribution.id DESC
            LIMIT 1
        """

    main_scope = main_owned_sql("contribution", table="entity_tabular_contributions")
    if branch_id is None:
        endpoint_joins = f"""
        JOIN LATERAL (
            {candidate(main_scope)}
        ) selected ON TRUE
        """
        selected_columns = """
            selected.entity_id,
            selected.entity_project_id,
            selected.entity_tenant_id
        """
        endpoint_present = "TRUE"
        access_tuple = "selected.entity_access_tuple_id"
    else:
        endpoint_joins = f"""
        LEFT JOIN LATERAL (
            {
            candidate(
                branch_owned_sql(
                    "contribution",
                    param="current_project_branch_id",
                    table="entity_tabular_contributions",
                )
            )
        }
        ) branch_target ON TRUE
        LEFT JOIN LATERAL (
            {candidate(main_scope)}
        ) main_target ON branch_target.entity_id IS NULL
        """
        selected_columns = """
            COALESCE(branch_target.entity_id, main_target.entity_id) AS entity_id,
            COALESCE(
                branch_target.entity_project_id,
                main_target.entity_project_id
            ) AS entity_project_id,
            COALESCE(
                branch_target.entity_tenant_id,
                main_target.entity_tenant_id
            ) AS entity_tenant_id
        """
        endpoint_present = "COALESCE(branch_target.entity_id, main_target.entity_id) IS NOT NULL"
        access_tuple = (
            "COALESCE(branch_target.entity_access_tuple_id, main_target.entity_access_tuple_id)"
        )
    if restricted:
        endpoint_present += (
            f" AND ({access_tuple} IS NULL"
            f" OR {access_tuple} = ANY(CAST(:readable_tuple_ids AS uuid[])))"
        )

    return text(
        f"""
        WITH RECURSIVE
        {effective_revision_membership_cte(inline=True)},
        requested AS MATERIALIZED (
            {requested_rows}
        )
        SELECT
            requested.row_key,
            {selected_columns}
        FROM requested
        {endpoint_joins}
        WHERE {endpoint_present}
        """
    )


def target_query_params(session: Session, *, project_id: uuid.UUID) -> dict[str, Any]:
    """Scope binds for ``relationship_target_endpoint_query``: branch and graph revision."""

    return {
        **branch_scope_sql_params(),
        "active_revision_id": active_entity_graph_revision_id(session, project_id=project_id),
    }


def target_access_params(readable_tuple_ids: frozenset[uuid.UUID] | None) -> dict[str, Any]:
    """The bind ``relationship_target_endpoint_query`` needs for the same restriction."""

    if readable_tuple_ids is None:
        return {}
    return {"readable_tuple_ids": sorted(str(tuple_id) for tuple_id in readable_tuple_ids)}


def call_with_cancellation(
    session: Session,
    operation: Callable[[], _T],
    *,
    cancellation_probe: Callable[[], None] | None,
) -> _T:
    """Run one blocking DBAPI operation and fail closed on a cancel race."""

    if cancellation_probe is None:
        return operation()
    dbapi_connection = session.connection().connection
    stopped = threading.Event()
    cancellation_error: list[BaseException] = []

    def monitor() -> None:
        while not stopped.wait(_CANCEL_POLL_SECONDS):
            try:
                cancellation_probe()
            except BaseException as exc:
                cancellation_error.append(exc)
                dbapi_connection.cancel()
                return

    watcher = threading.Thread(target=monitor, name="relationship-target-cancel", daemon=True)
    watcher.start()
    operation_error: BaseException | None = None
    try:
        result = operation()
    except BaseException as exc:
        operation_error = exc
    finally:
        stopped.set()
        watcher.join()
    if cancellation_error:
        if operation_error is not None:
            raise cancellation_error[0] from operation_error
        raise cancellation_error[0]
    if operation_error is not None:
        raise operation_error
    return result


def execute_with_cancellation(
    session: Session,
    statement: Any,
    parameters: dict[str, Any],
    *,
    cancellation_probe: Callable[[], None] | None,
) -> Any:
    """Execute SQL while a side-thread polls the worker lease/cancel fence."""

    return call_with_cancellation(
        session,
        lambda: session.execute(statement, parameters),
        cancellation_probe=cancellation_probe,
    )


__all__ = [
    "call_with_cancellation",
    "execute_with_cancellation",
    "relationship_target_endpoint_query",
    "target_access_params",
    "target_query_params",
]
