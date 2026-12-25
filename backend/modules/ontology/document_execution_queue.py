"""Document entity execution queue health for ontology projection."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.models.assets.graph_executions import AssetGraphExecutionStatus


def document_entity_execution_queue_health(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> dict[str, Any]:
    row = (
        session.execute(
            text(_queue_health_sql(tenant_scoped=tenant_id is not None)),
            {
                "project_id": project_id,
                "tenant_id": tenant_id,
                "queued": AssetGraphExecutionStatus.QUEUED,
                "running": AssetGraphExecutionStatus.RUNNING,
                "succeeded": AssetGraphExecutionStatus.SUCCEEDED,
                "dead_letter": AssetGraphExecutionStatus.DEAD_LETTER,
                "cancelled": AssetGraphExecutionStatus.CANCELLED,
            },
        )
        .mappings()
        .one()
    )
    count_keys = {
        "eligible_documents",
        "executions",
        "documents_without_execution",
        "documents_with_multiple_executions",
        "invalid_dedupe_key_executions",
        "queued",
        "running",
        "succeeded",
        "dead_letter",
        "cancelled",
        "non_succeeded_executions",
        "stale_succeeded_executions",
    }
    payload: dict[str, Any] = {}
    for key, value in row.items():
        payload[key] = int(value or 0) if key in count_keys else value
    return payload


def _queue_health_sql(*, tenant_scoped: bool = False) -> str:
    document_tenant_predicate = (
        "d.tenant_id = :tenant_id" if tenant_scoped else "d.tenant_id IS NULL"
    )
    execution_tenant_predicate = (
        "e.tenant_id = :tenant_id" if tenant_scoped else "e.tenant_id IS NULL"
    )
    return f"""
            WITH eligible_documents AS (
                SELECT
                    d.id,
                    d.updated_at AS latest_document_updated_at
                FROM documents d
                WHERE d.project_id = :project_id
                  AND {document_tenant_predicate}
                  AND d.deleted_at IS NULL
                  AND d.archived_at IS NULL
                  AND d.processing_status = 'complete'
                  AND d.kind = 'text'
                  AND d.chunk_count > 0
            ),
            document_rollups AS (
                SELECT
                    d.id,
                    d.latest_document_updated_at,
                    count(e.id)::bigint AS execution_count,
                    count(e.id) FILTER (
                        WHERE e.dedupe_key IS DISTINCT FROM (
                            coalesce(e.tenant_id::text, 'legacy')
                            || chr(31) || coalesce(e.project_branch_id::text, 'main')
                            || chr(31) || e.asset_key
                            || chr(31) || coalesce(e.partition_key, '')
                        )
                    )::bigint AS invalid_dedupe_key_executions,
                    count(e.id) FILTER (WHERE e.status = :queued)::bigint AS queued,
                    count(e.id) FILTER (WHERE e.status = :running)::bigint AS running,
                    count(e.id) FILTER (WHERE e.status = :succeeded)::bigint AS succeeded,
                    count(e.id) FILTER (WHERE e.status = :dead_letter)::bigint AS dead_letter,
                    count(e.id) FILTER (WHERE e.status = :cancelled)::bigint AS cancelled,
                    count(e.id) FILTER (WHERE e.status != :succeeded)::bigint
                        AS non_succeeded_executions,
                    max(e.last_finished_at) FILTER (WHERE e.status = :succeeded)
                        AS latest_succeeded_finished_at,
                    min(e.created_at) FILTER (WHERE e.status = :queued)
                        AS oldest_queued_at,
                    min(e.last_started_at) FILTER (WHERE e.status = :running)
                        AS oldest_running_started_at,
                    min(e.dead_lettered_at) FILTER (WHERE e.status = :dead_letter)
                        AS oldest_dead_lettered_at,
                    min(e.updated_at) FILTER (WHERE e.status = :cancelled)
                        AS oldest_cancelled_at
                FROM eligible_documents d
                LEFT JOIN asset_graph_executions e
                  ON e.partition_key = d.id::text
                 AND e.asset_key = 'entities'
                 AND {execution_tenant_predicate}
                GROUP BY d.id, d.latest_document_updated_at
            )
            SELECT
                count(*)::bigint AS eligible_documents,
                coalesce(sum(d.execution_count), 0)::bigint AS executions,
                count(*) FILTER (WHERE d.execution_count = 0)::bigint
                    AS documents_without_execution,
                count(*) FILTER (
                    WHERE d.execution_count > 1
                )::bigint AS documents_with_multiple_executions,
                coalesce(sum(d.invalid_dedupe_key_executions), 0)::bigint
                    AS invalid_dedupe_key_executions,
                coalesce(sum(d.queued), 0)::bigint AS queued,
                coalesce(sum(d.running), 0)::bigint AS running,
                coalesce(sum(d.succeeded), 0)::bigint AS succeeded,
                coalesce(sum(d.dead_letter), 0)::bigint AS dead_letter,
                coalesce(sum(d.cancelled), 0)::bigint AS cancelled,
                coalesce(sum(d.non_succeeded_executions), 0)::bigint
                    AS non_succeeded_executions,
                count(*) FILTER (
                    WHERE d.succeeded > 0
                      AND (
                        d.latest_succeeded_finished_at IS NULL
                        OR d.latest_succeeded_finished_at < d.latest_document_updated_at
                      )
                )::bigint AS stale_succeeded_executions,
                min(d.oldest_queued_at) AS oldest_queued_at,
                min(d.oldest_running_started_at) AS oldest_running_started_at,
                min(d.oldest_dead_lettered_at) AS oldest_dead_lettered_at,
                min(d.oldest_cancelled_at) AS oldest_cancelled_at
            FROM document_rollups d
            """


def document_entity_execution_queue_failures(queue: dict[str, Any] | None) -> list[str]:
    if not queue:
        return []
    failures: list[str] = []
    for key, label in (
        ("documents_without_execution", "eligible document(s) without an entities execution"),
        ("documents_with_multiple_executions", "document(s) with multiple entities executions"),
        ("invalid_dedupe_key_executions", "entities execution(s) with invalid dedupe key"),
        ("queued", "queued entities execution(s)"),
        ("running", "running entities execution(s)"),
        ("dead_letter", "dead-lettered entities execution(s)"),
        ("cancelled", "cancelled entities execution(s)"),
        ("stale_succeeded_executions", "stale succeeded entities execution(s)"),
    ):
        count = int(queue.get(key) or 0)
        if count:
            failures.append(f"document projection queue has {count} {label}")
    return failures


__all__ = [
    "document_entity_execution_queue_failures",
    "document_entity_execution_queue_health",
]
