"""Compaction helpers for high-volume managed-pipeline progress events."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import text
from sqlmodel import Session


@dataclass(frozen=True)
class ProgressEventCompactionResult:
    candidate_rows: int
    rows_compacted: int
    batches: int
    dry_run: bool


def compact_redundant_node_progress_events(
    session: Session,
    *,
    tenant_id: uuid.UUID | None = None,
    project_id: uuid.UUID | None = None,
    dry_run: bool = False,
    batch_size: int = 50_000,
    max_batches: int | None = None,
) -> ProgressEventCompactionResult:
    """Delete repeated progress snapshots while keeping phase boundaries."""

    normalized_batch_size = max(1, int(batch_size))
    params = {
        "tenant_id": tenant_id,
        "tenant_filter_enabled": tenant_id is not None,
        "project_id": project_id,
        "project_filter_enabled": project_id is not None,
        "batch_size": normalized_batch_size,
    }
    candidate_rows = int(
        session.execute(text(_REDUNDANT_PROGRESS_EVENT_COUNT_SQL), params).scalar() or 0
    )
    if dry_run or candidate_rows == 0:
        return ProgressEventCompactionResult(
            candidate_rows=candidate_rows,
            rows_compacted=0,
            batches=0,
            dry_run=dry_run,
        )

    rows_compacted = 0
    batches = 0
    while max_batches is None or batches < max_batches:
        batch_rows = int(
            session.execute(text(_REDUNDANT_PROGRESS_EVENT_DELETE_SQL), params).scalar() or 0
        )
        if batch_rows == 0:
            break
        rows_compacted += batch_rows
        batches += 1
        if batch_rows < normalized_batch_size:
            break

    return ProgressEventCompactionResult(
        candidate_rows=candidate_rows,
        rows_compacted=rows_compacted,
        batches=batches,
        dry_run=False,
    )


_PROGRESS_EVENT_FILTER_SQL = """
    event.kind = 'node.progress'
    AND (
        :tenant_filter_enabled IS FALSE
        OR (
            (:tenant_id IS NULL AND event.tenant_id IS NULL)
            OR event.tenant_id = :tenant_id
        )
    )
    AND (:project_filter_enabled IS FALSE OR event.project_id = :project_id)
    """

_REDUNDANT_PROGRESS_EVENT_ROWS_SQL = "\n".join(
    (
        """
    WITH ranked AS (
        SELECT
            event.id,
            row_number() OVER (
                PARTITION BY event.run_id, event.node_key, event.payload ->> 'phase'
                ORDER BY event.emitted_at ASC, event.id ASC
            ) AS first_rank,
            row_number() OVER (
                PARTITION BY event.run_id, event.node_key, event.payload ->> 'phase'
                ORDER BY event.emitted_at DESC, event.id DESC
            ) AS last_rank
        FROM managed_pipeline_run_events event
        WHERE
    """,
        _PROGRESS_EVENT_FILTER_SQL,
        """
    )
    SELECT id
    FROM ranked
    WHERE first_rank > 1 AND last_rank > 1
    """,
    )
)

_REDUNDANT_PROGRESS_EVENT_COUNT_SQL = "\n".join(
    (
        """
    SELECT count(*)::bigint
    FROM (
    """,
        _REDUNDANT_PROGRESS_EVENT_ROWS_SQL,
        """
    ) redundant
    """,
    )
)

_REDUNDANT_PROGRESS_EVENT_DELETE_SQL = "\n".join(
    (
        """
    WITH redundant AS (
    """,
        _REDUNDANT_PROGRESS_EVENT_ROWS_SQL,
        """
        ORDER BY id
        LIMIT :batch_size
    ),
    deleted AS (
        DELETE FROM managed_pipeline_run_events event
        USING redundant
        WHERE event.id = redundant.id
        RETURNING 1
    )
    SELECT count(*)::bigint
    FROM deleted
    """,
    )
)


__all__ = [
    "ProgressEventCompactionResult",
    "compact_redundant_node_progress_events",
]
