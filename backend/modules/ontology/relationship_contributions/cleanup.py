"""Stale cleanup helpers for source-backed relationship contributions."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, cast

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility import owned_namespace_ids_sql, same_scope_sql
from backend.modules.ontology.relationship_contributions.active_key_staging import (
    create_relationship_contribution_active_key_table,
    drop_relationship_contribution_active_key_table,
    stage_relationship_contribution_active_keys,
    validated_temp_table_name,
)
from backend.modules.ontology.relationship_contributions.assertion_cleanup_page import (
    assertion_page_ctes,
    disabled_assertion_page_ctes,
)
from backend.modules.ontology.relationship_contributions.branch_cleanup import (
    record_branch_relationship_deletions,
)
from backend.modules.ontology.relationship_contributions.legacy_cleanup import (
    delete_stale_relationship_contributions,
)
from backend.modules.ontology.relationship_contributions.tabular_assertions import (
    tabular_mapping_id_for_relationship_scope,
)
from backend.modules.ontology.tabular_mapping.materialization.affected_scope import AffectedRowScope
from backend.modules.ontology.tabular_mapping.materialization.progress import (
    add_stage_sample,
    start_stage,
)

RELATIONSHIP_CONTRIBUTION_STATUS_ACTIVE = "active"
RELATIONSHIP_CONTRIBUTION_STATUS_STALE = "stale"
_PAGE_SIZE = 5_000
# Probe support with one uncorrelated array, never per candidate: under stale
# statistics a correlated probe can rescan the whole tenant for every candidate.
_CANDIDATE_IDS = "ARRAY(SELECT relationship_id FROM candidates)"


@dataclass
class CleanupScan:
    """Connection-independent keyset cursors; restart safely rescans retained evidence."""

    contribution_after: uuid.UUID | None = None
    assertion_row_key_after: str | None = None
    assertion_contribution_after: uuid.UUID | None = None
    assertion_after: uuid.UUID | None = None
    scanned: int = 0
    contributions_done: bool = False
    assertions_done: bool = False


def _in_run_scope(alias: str, table: str) -> str:
    """Rows of ``table`` owned by the scope bound to ``:project_branch_id``."""

    return same_scope_sql(f"{alias}.project_branch_id", ":project_branch_id", left_table=table)


def delete_stale_relationship_contributions_using_active_key_table(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    projector_id: str,
    write_scope: str,
    active_key_table_name: str | None = None,
    active_key_run_id: uuid.UUID | None = None,
    active_key_generation: uuid.UUID | None = None,
    active_assertion_run_id: uuid.UUID | None = None,
    checkpoint: Callable[[], None] | None = None,
    page_observer: Callable[[int, int, int], None] | None = None,
    stage_timings: dict[str, float] | None = None,
    delete_all_in_scope: bool = False,
    affected_scope: AffectedRowScope | None = None,
) -> tuple[int, int]:
    """Delete stale scoped contributions in bounded, checkpointable pages.

    Every page derives its state in one set-based query and consumes it before
    returning. Nothing depends on a temporary table surviving a checkpoint
    commit or on a pooled connection being reused.
    """

    if (active_key_table_name is None) == (active_key_run_id is None):
        raise ValueError("provide exactly one active-key table or materialization run")
    if active_key_run_id is not None and active_key_generation is None:
        raise ValueError("run-backed active keys require a scratch generation")
    if checkpoint is not None and active_key_table_name is not None:
        raise ValueError("checkpointed cleanup requires run-backed active keys")

    deleted_contributions = 0
    deleted_relationships = 0
    scan = CleanupScan()
    while True:
        previously_scanned = scan.scanned
        page_contributions, page_relationships = _delete_stale_relationship_page(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            projector_id=projector_id,
            write_scope=write_scope,
            active_key_table_name=active_key_table_name,
            active_key_run_id=active_key_run_id,
            active_key_generation=active_key_generation,
            active_assertion_run_id=active_assertion_run_id,
            scan=scan,
            stage_timings=stage_timings,
            delete_all_in_scope=delete_all_in_scope,
            affected_scope=affected_scope,
        )
        scanned = scan.scanned - previously_scanned
        if page_observer is not None:
            page_observer(scanned, page_contributions, page_relationships)
        if page_contributions == 0 and scanned == 0:
            return deleted_contributions, deleted_relationships
        deleted_contributions += page_contributions
        deleted_relationships += page_relationships
        if checkpoint is not None:
            checkpoint()


def _delete_stale_relationship_page(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    projector_id: str,
    write_scope: str,
    active_key_table_name: str | None,
    active_key_run_id: uuid.UUID | None,
    active_key_generation: uuid.UUID | None,
    active_assertion_run_id: uuid.UUID | None,
    scan: CleanupScan | None = None,
    stage_timings: dict[str, float] | None = None,
    delete_all_in_scope: bool = False,
    affected_scope: AffectedRowScope | None = None,
) -> tuple[int, int]:
    """Delete one page without connection-local intermediate state."""

    if (active_key_table_name is None) == (active_key_run_id is None):
        raise ValueError("provide exactly one active-key table or materialization run")
    if active_key_run_id is not None and active_key_generation is None:
        raise ValueError("run-backed active keys require a scratch generation")

    if scan is None:
        scan = CleanupScan()
    table_prefix = (
        validated_temp_table_name(active_key_table_name)
        if active_key_table_name is not None
        else None
    )
    if active_key_run_id is None:
        active_key_lookup = (
            f"SELECT 1 FROM LATERAL (SELECT 1 FROM {table_prefix} active_keys "
            "WHERE active_keys.contribution_key = c.contribution_key LIMIT 1) active_key"
        )
    else:
        active_key_lookup = (
            "SELECT 1 FROM LATERAL ("
            "SELECT 1 FROM tabular_materialization_run_keys active_keys "
            "WHERE active_keys.run_id = :active_key_run_id "
            "AND active_keys.generation = :active_key_generation "
            "AND active_keys.kind = 'relationship_key' "
            "AND active_keys.key = c.contribution_key LIMIT 1"
            ") active_key"
        )

    tenant_filter = (
        "AND c.tenant_id IS NULL" if tenant_id is None else "AND c.tenant_id = :tenant_id"
    )
    if delete_all_in_scope:
        active_key_lookup = "SELECT 1 WHERE FALSE"
    other_tenant_filter = (
        "AND other_contribution.tenant_id IS NULL"
        if tenant_id is None
        else "AND other_contribution.tenant_id = :tenant_id"
    )
    current_branch_id = current_project_branch_id()
    params: dict[str, Any] = {
        "tenant_id": tenant_id,
        "project_id": project_id,
        "projector_id": projector_id,
        "write_scope": write_scope,
        "active_status": RELATIONSHIP_CONTRIBUTION_STATUS_ACTIVE,
        "project_branch_id": current_branch_id,
        "active_key_run_id": active_key_run_id,
        "active_key_generation": active_key_generation,
        "active_assertion_run_id": active_assertion_run_id,
        "contribution_after": scan.contribution_after,
        "assertion_row_key_after": scan.assertion_row_key_after,
        "assertion_contribution_after": scan.assertion_contribution_after,
        "assertion_after": scan.assertion_after,
    }

    if affected_scope is not None:
        params.update(affected_scope.params())
    mapping_id = tabular_mapping_id_for_relationship_scope(projector_id, write_scope)
    assertions_enabled = active_assertion_run_id is not None and mapping_id is not None
    # Main's assertions include merged member branches'.
    assertion_namespaces = owned_namespace_ids_sql(current_branch_id, param="project_branch_id")
    if assertions_enabled:
        params["mapping_id"] = mapping_id
        stale_assertions_cte = assertion_page_ctes(
            assertion_namespaces=assertion_namespaces,
            tenant_id=tenant_id,
            assertions_done=scan.assertions_done,
            has_cursor=scan.assertion_after is not None,
            page_size=_PAGE_SIZE,
            delete_all_in_scope=delete_all_in_scope,
            affected_filter=(
                affected_scope.sql("contribution.row_key") if affected_scope is not None else "TRUE"
            ),
        )
    else:
        stale_assertions_cte = disabled_assertion_page_ctes()

    # These are non-null primary keys. Uncorrelated membership lets PostgreSQL
    # hash the bounded page and reject stale support before fetching its source.
    stale_assertion_exclusion = (
        """
        AND (other_assertion.branch_scope_id, other_assertion.assertion_id) NOT IN (
            SELECT branch_scope_id, assertion_id FROM stale_assertions
        )
        """
        if assertions_enabled
        else ""
    )

    affected_filter = (
        affected_scope.sql("c.evidence_locator->>'row_key'")
        if affected_scope is not None
        else "TRUE"
    )
    support_in_scope = _in_run_scope("support_contribution", "entity_tabular_contributions")
    other_in_scope = _in_run_scope("other_contribution", "ontology_relationship_contributions")
    assertion_same_branch = same_scope_sql(
        "other_assertion.project_branch_id",
        "support_contribution.project_branch_id",
        left_table="tabular_relationship_assertions",
        right_table="entity_tabular_contributions",
    )
    started = start_stage()
    result = session.execute(
        text(
            f"""
            WITH contribution_page AS MATERIALIZED (
                SELECT c.id AS contribution_id, c.relationship_id, c.contribution_key
                FROM ontology_relationship_contributions c
                WHERE c.project_id = :project_id
                  {"AND FALSE" if scan.contributions_done else ""}
                  {tenant_filter}
                  AND {_in_run_scope("c", "ontology_relationship_contributions")}
                  AND c.projector_id = :projector_id
                  AND c.write_scope = :write_scope
                  AND {affected_filter}
                  {"AND c.id > :contribution_after" if scan.contribution_after else ""}
                ORDER BY c.id
                LIMIT {_PAGE_SIZE}
            ),
            stale AS MATERIALIZED (
                SELECT c.contribution_id, c.relationship_id
                FROM contribution_page c
                WHERE NOT EXISTS ({active_key_lookup})
            ),
            {stale_assertions_cte},
            candidates AS MATERIALIZED (
                SELECT relationship_id FROM stale WHERE relationship_id IS NOT NULL
                UNION
                SELECT relationship_id
                FROM stale_assertions
                WHERE relationship_id IS NOT NULL
            ),
            supported AS MATERIALIZED (
                SELECT other_assertion.relationship_id
                FROM tabular_relationship_assertions other_assertion
                JOIN entity_tabular_contributions support_contribution
                  ON support_contribution.id = other_assertion.entity_tabular_contribution_id
                WHERE other_assertion.relationship_id = ANY({_CANDIDATE_IDS})
                  AND other_assertion.branch_scope_id = ANY({assertion_namespaces})
                  AND support_contribution.project_id = :project_id
                  AND support_contribution.tenant_id IS NOT DISTINCT FROM :tenant_id
                  AND {support_in_scope}
                  AND {assertion_same_branch}
                  {stale_assertion_exclusion}
                UNION
                SELECT other_contribution.relationship_id
                FROM ontology_relationship_contributions other_contribution
                WHERE other_contribution.relationship_id = ANY({_CANDIDATE_IDS})
                  AND other_contribution.project_id = :project_id
                  {other_tenant_filter}
                  AND {other_in_scope}
                  AND other_contribution.status = :active_status
                  AND other_contribution.id NOT IN (SELECT contribution_id FROM stale)
            ),
            deletable_relationships AS MATERIALIZED (
                SELECT candidate.relationship_id
                FROM candidates candidate
                WHERE candidate.relationship_id NOT IN (SELECT relationship_id FROM supported)
            )
            SELECT 'contribution' AS kind,
                   stale.contribution_id,
                   stale.relationship_id,
                   NULL::uuid AS branch_scope_id,
                   NULL::uuid AS assertion_id,
                   NULL::text AS assertion_row_key,
                   NULL::bigint AS scanned_count
            FROM stale
            UNION ALL
            SELECT 'assertion' AS kind,
                   NULL::uuid AS contribution_id,
                   stale_assertions.relationship_id,
                   stale_assertions.branch_scope_id,
                   stale_assertions.assertion_id,
                   stale_assertions.assertion_row_key,
                   NULL::bigint AS scanned_count
            FROM stale_assertions
            UNION ALL
            SELECT 'relationship' AS kind,
                   NULL::uuid AS contribution_id,
                   deletable.relationship_id,
                   NULL::uuid AS branch_scope_id,
                   NULL::uuid AS assertion_id,
                   NULL::text AS assertion_row_key,
                   NULL::bigint AS scanned_count
            FROM deletable_relationships deletable
            UNION ALL
            SELECT 'scanned_contribution', contribution_id, NULL::uuid,
                   NULL::uuid, NULL::uuid, NULL::text, 1::bigint FROM contribution_page
            UNION ALL
            SELECT 'scanned_assertion', entity_tabular_contribution_id, NULL::uuid,
                   NULL::uuid, assertion_id, assertion_row_key, scanned_count
            FROM assertion_cursor
            """
        ),
        params,
    )
    stale_ids: list[uuid.UUID] = []
    stale_assertion_keys: list[tuple[uuid.UUID, uuid.UUID]] = []
    relationship_ids: set[uuid.UUID] = set()
    contribution_scanned = 0
    assertion_scanned = 0
    for (
        kind,
        contribution_id,
        relationship_id,
        assertion_scope,
        assertion_id,
        assertion_row_key,
        scanned_count,
    ) in result:
        if kind == "scanned_contribution":
            scan.contribution_after = max(
                scan.contribution_after or contribution_id, contribution_id
            )
            scan.scanned += 1
            contribution_scanned += 1
        elif kind == "scanned_assertion":
            scan.assertion_row_key_after = assertion_row_key
            scan.assertion_contribution_after = contribution_id
            scan.assertion_after = assertion_id
            scan.scanned += scanned_count
            assertion_scanned += scanned_count
        elif kind == "contribution":
            stale_ids.append(contribution_id)
        elif kind == "assertion":
            stale_assertion_keys.append((assertion_scope, assertion_id))
        else:
            relationship_ids.add(relationship_id)

    scan.contributions_done = contribution_scanned < _PAGE_SIZE
    scan.assertions_done = assertion_scanned < _PAGE_SIZE
    stale_count = len(stale_ids) + len(stale_assertion_keys)
    if stage_timings is not None:
        add_stage_sample(
            stage_timings,
            "delete_relationship_outputs.select_page",
            started,
            items=contribution_scanned + assertion_scanned,
        )
    if stale_count == 0:
        return 0, 0

    started = start_stage()
    record_branch_relationship_deletions(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        relationship_ids=relationship_ids,
        stage_timings=stage_timings,
    )
    if stage_timings is not None:
        add_stage_sample(
            stage_timings,
            "delete_relationship_outputs.branch_markers",
            started,
            items=len(relationship_ids),
        )
    started = start_stage()
    if stale_ids:
        session.execute(
            text(
                "DELETE FROM ontology_relationship_contributions "
                "WHERE id = ANY(CAST(:stale_ids AS uuid[]))"
            ),
            {"stale_ids": stale_ids},
        )
    if stale_assertion_keys:
        assertion_scopes = [scope for scope, _ in stale_assertion_keys]
        assertion_ids = [assertion_id for _, assertion_id in stale_assertion_keys]
        session.execute(
            text(
                "DELETE FROM tabular_relationship_assertions "
                "WHERE (branch_scope_id, assertion_id) IN ("
                "SELECT scopes, ids FROM unnest("
                "CAST(:assertion_scopes AS uuid[]), CAST(:assertion_ids AS uuid[])"
                ") AS pairs(scopes, ids))"
            ),
            {"assertion_scopes": assertion_scopes, "assertion_ids": assertion_ids},
        )
    session.flush()
    if stage_timings is not None:
        add_stage_sample(
            stage_timings, "delete_relationship_outputs.delete_evidence", started, items=stale_count
        )
    started = start_stage()
    edge_tenant_filter = (
        "AND relationship.tenant_id IS NULL"
        if tenant_id is None
        else "AND relationship.tenant_id = :tenant_id"
    )
    from backend.modules.ontology.tabular_mapping.materialization.input_writes import (
        materialization_input_write,
    )

    with materialization_input_write(session, "relationship", relationship_ids):
        relationship_delete = session.execute(
            text(
                f"""
            DELETE FROM entity_relationships relationship
            WHERE relationship.id = ANY(CAST(:relationship_ids AS uuid[]))
              AND relationship.project_id = :project_id
              {edge_tenant_filter}
              AND {_in_run_scope("relationship", "entity_relationships")}
            """
            ),
            {**params, "relationship_ids": list(relationship_ids)},
        )
    deleted_relationships = cast(Any, relationship_delete).rowcount or 0
    if deleted_relationships:
        session.flush()
    if stage_timings is not None:
        add_stage_sample(
            stage_timings,
            "delete_relationship_outputs.delete_edges",
            started,
            items=deleted_relationships,
        )
    return stale_count, deleted_relationships


__all__ = [
    "RELATIONSHIP_CONTRIBUTION_STATUS_ACTIVE",
    "RELATIONSHIP_CONTRIBUTION_STATUS_STALE",
    "create_relationship_contribution_active_key_table",
    "delete_stale_relationship_contributions",
    "delete_stale_relationship_contributions_using_active_key_table",
    "drop_relationship_contribution_active_key_table",
    "stage_relationship_contribution_active_keys",
]
