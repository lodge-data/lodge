"""Resolve a batch's scope selector to a concrete, ordered document-id list.

Reuses the document-entity execution-queue eligibility predicate (the same base
CTE behind ``document_entity_execution_queue_health``): a document is
extractable when it is a live, complete, chunked text document in the project.
On top of that base set the scope selectors pick:

- ``all``        every eligible document
- ``never_run``  documents with no succeeded ``entities`` execution
- ``stale``      succeeded documents whose text changed since the last success
- ``selected``   an explicit id list, validated to the project (live docs only)

Staleness mirrors the queue-health definition exactly (latest succeeded
``entities`` execution finished before the document's ``updated_at``), so the
extraction console and the completeness dashboard agree on what "stale" means.
"""

from __future__ import annotations

import uuid

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_scope import (
    branch_resource_overlay_predicate_sql,
    branch_scope_sql_params,
    exact_branch_predicate_sql,
)
from backend.models.assets.graph_executions import AssetGraphExecutionStatus
from backend.models.knowledge.ontology_extraction_batches import (
    SCOPE_KIND_ALL,
    SCOPE_KIND_NEVER_RUN,
    SCOPE_KIND_SELECTED,
    SCOPE_KIND_STALE,
    SCOPE_KINDS,
)


def _eligible_rollup_cte(*, tenant_scoped: bool) -> str:
    """The eligible-document base set + per-document succeeded-run rollup.

    Identical eligibility predicate to ``document_entity_execution_queue_health``
    so the two surfaces never disagree on which documents are extractable."""
    # Tenanted projects must also include legacy NULL-tenant rows: pre-tenant
    # backfills stamped project_id but left asset-level tenant_id NULL (same
    # convention as the completeness dashboard's _project_tenant_filter).
    # Project access is verified before any of this SQL runs.
    document_tenant_predicate = (
        "(d.tenant_id = :tenant_id OR d.tenant_id IS NULL)"
        if tenant_scoped
        else "d.tenant_id IS NULL"
    )
    execution_tenant_predicate = (
        "(e.tenant_id = :tenant_id OR e.tenant_id IS NULL)"
        if tenant_scoped
        else "e.tenant_id IS NULL"
    )
    document_branch_predicate = branch_resource_overlay_predicate_sql(
        "d", resource_kind="document", column="project_branch_id"
    )
    execution_branch_predicate = exact_branch_predicate_sql("e", column="project_branch_id")
    return f"""
        WITH eligible_documents AS (
            SELECT d.id, d.created_at, d.updated_at
            FROM documents d
            WHERE d.project_id = :project_id
              AND {document_tenant_predicate}
              AND {document_branch_predicate}
              AND d.deleted_at IS NULL
              AND d.archived_at IS NULL
              AND d.processing_status = 'complete'
              AND d.kind = 'text'
              AND d.chunk_count > 0
        ),
        document_rollups AS (
            SELECT
                d.id,
                d.created_at,
                d.updated_at,
                count(e.id) FILTER (WHERE e.status = :succeeded)::bigint AS succeeded,
                max(e.last_finished_at) FILTER (WHERE e.status = :succeeded)
                    AS latest_succeeded_finished_at
            FROM eligible_documents d
            LEFT JOIN asset_graph_executions e
              ON e.partition_key = d.id::text
             AND e.asset_key = 'entities'
             AND {execution_tenant_predicate}
             AND {execution_branch_predicate}
            GROUP BY d.id, d.created_at, d.updated_at
        )
    """


def _scope_predicate(scope_kind: str) -> str:
    """The WHERE clause over ``document_rollups`` for a non-selected scope."""
    if scope_kind == SCOPE_KIND_ALL:
        return "TRUE"
    if scope_kind == SCOPE_KIND_NEVER_RUN:
        return "r.succeeded = 0"
    if scope_kind == SCOPE_KIND_STALE:
        return (
            "r.succeeded > 0 AND ("
            "r.latest_succeeded_finished_at IS NULL "
            "OR r.latest_succeeded_finished_at < r.updated_at)"
        )
    raise ValueError(f"unsupported scope_kind for rollup query: {scope_kind!r}")


def _rollup_params(*, project_id: uuid.UUID, tenant_id: uuid.UUID | None) -> dict[str, object]:
    return {
        "project_id": project_id,
        "tenant_id": tenant_id,
        "succeeded": AssetGraphExecutionStatus.SUCCEEDED,
        **branch_scope_sql_params(),
    }


def _dedupe_preserving_order(ids: list[uuid.UUID]) -> list[uuid.UUID]:
    seen: set[uuid.UUID] = set()
    ordered: list[uuid.UUID] = []
    for value in ids:
        if value in seen:
            continue
        seen.add(value)
        ordered.append(value)
    return ordered


def _validated_selected_ids(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    document_ids: list[uuid.UUID],
) -> list[uuid.UUID]:
    """Filter the caller's ids to EXTRACTABLE documents in the project (+tenant).

    Applies the same eligibility predicate as the ``all`` / ``stale`` /
    ``never_run`` scopes (complete, text, chunked) so an ineligible selected
    document is excluded up front rather than dispatched as a no-op that still
    counts as a "success". Preserves the caller's order (their selection order in
    the table) after de-duplication so a resume processes the same documents in
    the same order."""
    ordered = _dedupe_preserving_order(list(document_ids))
    if not ordered:
        return []
    # Same legacy NULL-tenant inclusion as _eligible_rollup_cte.
    tenant_predicate = (
        "(d.tenant_id = :tenant_id OR d.tenant_id IS NULL)"
        if tenant_id is not None
        else "d.tenant_id IS NULL"
    )
    branch_predicate = branch_resource_overlay_predicate_sql(
        "d", resource_kind="document", column="project_branch_id"
    )
    rows = session.execute(
        text(
            f"""
            SELECT d.id
            FROM documents d
            WHERE d.project_id = :project_id
              AND {tenant_predicate}
              AND {branch_predicate}
              AND d.deleted_at IS NULL
              AND d.archived_at IS NULL
              AND d.processing_status = 'complete'
              AND d.kind = 'text'
              AND d.chunk_count > 0
              AND d.id = ANY(:ids)
            """
        ),
        {
            "project_id": project_id,
            "tenant_id": tenant_id,
            "ids": ordered,
            **branch_scope_sql_params(),
        },
    ).all()
    valid = {row[0] for row in rows}
    return [value for value in ordered if value in valid]


def _resolve_candidate_scope(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    scope_kind: str,
    document_ids: list[uuid.UUID] | None = None,
) -> list[uuid.UUID]:
    """Resolve ``scope_kind`` to the ordered document ids the batch will extract."""
    if scope_kind not in SCOPE_KINDS:
        raise ValueError(f"unknown scope_kind {scope_kind!r}; expected one of {SCOPE_KINDS}")

    if scope_kind == SCOPE_KIND_SELECTED:
        return _validated_selected_ids(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            document_ids=document_ids or [],
        )

    sql = (
        _eligible_rollup_cte(tenant_scoped=tenant_id is not None)
        + f"""
        SELECT r.id
        FROM document_rollups r
        WHERE {_scope_predicate(scope_kind)}
        ORDER BY r.created_at ASC, r.id ASC
    """
    )
    rows = session.execute(
        text(sql), _rollup_params(project_id=project_id, tenant_id=tenant_id)
    ).all()
    return [row[0] for row in rows]


def resolve_batch_scope(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    scope_kind: str,
    document_ids: list[uuid.UUID] | None = None,
) -> list[uuid.UUID]:
    from backend.modules.ontology.document_extraction_admission import contract_ready_document_ids

    candidates = _resolve_candidate_scope(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        scope_kind=scope_kind,
        document_ids=document_ids,
    )
    return contract_ready_document_ids(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        document_ids=candidates,
    )


def count_batch_scope(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    scope_kind: str,
    document_ids: list[uuid.UUID] | None = None,
) -> int:
    """Preview exactly the same contract-ready sources that the worker admits."""
    return len(
        resolve_batch_scope(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            scope_kind=scope_kind,
            document_ids=document_ids,
        )
    )


__all__ = ["count_batch_scope", "resolve_batch_scope"]
