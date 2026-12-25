"""Scheduled retention purge task.

Runs the document retention purge via the existing
`retention_ops.purge_expired_documents()` helper and purges bounded
analytics telemetry. No-op if the retention window is disabled or no rows
are past the window.

Hard-deletes soft-deleted documents (and their chunks) whose deleted_at
is older than `LODGE_RETENTION_DAYS`. Search telemetry uses the same
window so query logs, click-through rows, agent search exploration records,
and public embed engagement have an enforced storage contract. Writes a
`retention.purge.scheduled` audit event.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, cast

import sqlalchemy as sa
from sqlalchemy.engine import CursorResult
from sqlmodel import Session

import backend.core.ops.retention as retention_ops
from backend.config import settings
from backend.core.ops.audit_log import record_event
from backend.models.agent_search_exploration import AgentSearchExploration
from backend.models.assets.embed_telemetry import PublicEmbedTelemetry
from backend.models.search.clicks import SearchClickEvent
from backend.models.search.queries import SearchQuery

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class TelemetryPurgeResult:
    cutoff: datetime
    search_queries_purged: int
    search_clicks_purged: int
    agent_search_explorations_purged: int
    public_embed_events_purged: int


def run_scheduled_retention_purge(session: Session) -> None:
    """Purge expired soft-deleted documents and record the outcome."""
    try:
        result = retention_ops.purge_expired_documents(session)
        telemetry = purge_expired_search_telemetry(session)
    except Exception as exc:
        record_event(
            session=session,
            event_type="retention.purge.scheduled",
            outcome="failure",
            actor=None,
            actor_email="scheduler",
            details={"error": str(exc)[:500]},
        )
        raise

    logger.info(
        "Scheduled retention purge: %d documents + %d chunks removed "
        "(cutoff=%s); telemetry q=%d clicks=%d agent=%d embeds=%d (cutoff=%s)",
        result.documents_purged,
        result.chunks_purged,
        result.cutoff.isoformat(),
        telemetry.search_queries_purged,
        telemetry.search_clicks_purged,
        telemetry.agent_search_explorations_purged,
        telemetry.public_embed_events_purged,
        telemetry.cutoff.isoformat(),
    )
    record_event(
        session=session,
        event_type="retention.purge.scheduled",
        actor=None,
        actor_email="scheduler",
        details={
            "documents_purged": result.documents_purged,
            "chunks_purged": result.chunks_purged,
            "cutoff": result.cutoff.isoformat(),
            "search_queries_purged": telemetry.search_queries_purged,
            "search_clicks_purged": telemetry.search_clicks_purged,
            "agent_search_explorations_purged": telemetry.agent_search_explorations_purged,
            "public_embed_events_purged": telemetry.public_embed_events_purged,
            "telemetry_cutoff": telemetry.cutoff.isoformat(),
        },
    )


def purge_expired_search_telemetry(
    session: Session,
    *,
    now: datetime | None = None,
) -> TelemetryPurgeResult:
    """Hard-delete search telemetry older than the retention window."""
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    cutoff = current - timedelta(days=settings.retention_days)
    clicks = _delete_older_than(session, SearchClickEvent, SearchClickEvent.emitted_at, cutoff)
    queries = _delete_older_than(session, SearchQuery, SearchQuery.emitted_at, cutoff)
    explorations = _delete_older_than(
        session,
        AgentSearchExploration,
        AgentSearchExploration.created_at,
        cutoff,
    )
    public_embed_events = _delete_older_than(
        session,
        PublicEmbedTelemetry,
        PublicEmbedTelemetry.created_at,
        cutoff,
    )
    return TelemetryPurgeResult(
        cutoff=cutoff,
        search_queries_purged=queries,
        search_clicks_purged=clicks,
        agent_search_explorations_purged=explorations,
        public_embed_events_purged=public_embed_events,
    )


def _delete_older_than(
    session: Session,
    model: type,
    column: Any,
    cutoff: datetime,
) -> int:
    result = cast(CursorResult[Any], session.execute(sa.delete(model).where(column < cutoff)))
    return int(result.rowcount or 0)
