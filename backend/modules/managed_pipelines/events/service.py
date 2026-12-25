"""Managed-pipeline run event emission contract."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import create_engine
from sqlmodel import Session, select

import backend.modules.managed_pipelines.runs.state as run_state
from backend.config import settings
from backend.core.clients.pg_keepalives import PG_KEEPALIVE_CONNECT_ARGS
from backend.models.pipelines import (
    ManagedPipelineRun,
    ManagedPipelineRunEvent,
    ManagedPipelineRunEventKind,
    ManagedPipelineRunNode,
)
from backend.modules.managed_pipelines.agent_task_common import postgres_json_safe_text

logger = logging.getLogger(__name__)
_progress_engine = None

PROVIDER_REQUEST_PHASE = "provider_request"


def emit_run_event(
    session: Session,
    run: ManagedPipelineRun,
    *,
    kind: str,
    node_key: Optional[str] = None,
    payload: Optional[dict[str, Any]] = None,
    now: datetime,
) -> None:
    """Append one ``ManagedPipelineRunEvent`` row."""
    event = ManagedPipelineRunEvent(
        run_id=run.id,
        project_id=run.project_id,
        tenant_id=run.tenant_id,
        node_key=node_key,
        kind=kind,
        payload=payload or {},
        emitted_at=now,
    )
    session.add(event)


def emit_node_progress(
    session: Session,
    run: ManagedPipelineRun,
    run_node: ManagedPipelineRunNode,
    *,
    phase: str,
    phase_label: str,
    message: str | None = None,
    counts: dict[str, Any] | None = None,
    details: dict[str, Any] | None = None,
    now: datetime,
) -> None:
    previous_counts = dict(run_node.counts or {})
    previous_phase = previous_counts.get("phase")
    merged_counts = dict(previous_counts)
    merged_counts.update(counts or {})
    merged_counts["phase"] = run_state.redacted_message(phase)
    merged_counts["phase_label"] = run_state.redacted_message(phase_label)
    run_node.counts = merged_counts
    run_node.updated_at = now
    run.updated_at = now
    payload: dict[str, Any] = {
        "phase": merged_counts["phase"],
        "phase_label": merged_counts["phase_label"],
        "counts": merged_counts,
    }
    if message:
        payload["message"] = run_state.redacted_message(message)
    if details:
        payload["details"] = details
    if previous_phase != merged_counts["phase"]:
        emit_run_event(
            session,
            run,
            kind=ManagedPipelineRunEventKind.NODE_PROGRESS.value,
            node_key=run_node.node_key,
            payload=payload,
            now=now,
        )
    session.add(run_node)
    session.add(run)


def safe_progress_message(phase: str, message: Any) -> str | None:
    if message is None:
        return None
    if phase == PROVIDER_REQUEST_PHASE:
        return "Provider request in progress"
    return str(message)


def emit_node_progress_isolated(
    *,
    run_id: uuid.UUID,
    node_key: str,
    phase: str,
    phase_label: str,
    message: str | None = None,
    counts: dict[str, Any] | None = None,
    details: dict[str, Any] | None = None,
    now: datetime | None = None,
) -> None:
    """Commit a progress event while a long synchronous node is still running."""
    try:
        event_time = now or datetime.now(timezone.utc)
        with Session(_get_progress_engine()) as progress_session:
            run = progress_session.get(ManagedPipelineRun, run_id)
            if run is None:
                return
            run_node = progress_session.exec(
                select(ManagedPipelineRunNode)
                .where(ManagedPipelineRunNode.run_id == run_id)
                .where(ManagedPipelineRunNode.node_key == node_key)
                .limit(1)
            ).first()
            if run_node is None:
                return
            if run_node.status in run_state.TERMINAL_RUN_STATUSES:
                return
            emit_node_progress(
                progress_session,
                run,
                run_node,
                phase=phase,
                phase_label=phase_label,
                message=message,
                counts=counts,
                details=details,
                now=event_time,
            )
            progress_session.commit()
    except Exception:
        logger.warning(
            "Failed to emit isolated pipeline progress run=%s node=%s phase=%s",
            run_id,
            node_key,
            phase,
            exc_info=True,
        )


def _get_progress_engine():
    global _progress_engine
    if _progress_engine is None:
        sync_url = settings.database_url.replace("+asyncpg", "")
        _progress_engine = create_engine(
            sync_url,
            pool_size=settings.worker_progress_pool_size,
            max_overflow=settings.worker_progress_max_overflow,
            # Self-healing like app_database.py: progress writes ride worker
            # threads that can idle across long provider fetches.
            pool_pre_ping=True,
            pool_recycle=1800,
            connect_args=PG_KEEPALIVE_CONNECT_ARGS,
        )
    return _progress_engine


def _bounded_json(value: Any, *, max_string: int = 20_000, max_items: int = 40) -> Any:
    if value is None or isinstance(value, bool | int | float):
        return value
    if isinstance(value, str):
        safe = postgres_json_safe_text(value)
        return safe if len(safe) <= max_string else safe[:max_string] + "... [truncated]"
    if isinstance(value, dict):
        bounded: dict[str, Any] = {}
        for index, (key, item) in enumerate(value.items()):
            if index >= max_items:
                bounded["_truncated"] = True
                break
            bounded[str(key)] = _bounded_json(item, max_string=max_string, max_items=max_items)
        return bounded
    if isinstance(value, list | tuple):
        bounded_items = [
            _bounded_json(item, max_string=max_string, max_items=max_items)
            for item in value[:max_items]
        ]
        if len(value) > max_items:
            bounded_items.append({"_truncated": True})
        return bounded_items
    return str(value)


def emit_node_diff_events(
    session: Session,
    run: ManagedPipelineRun,
    before: dict[str, str],
    run_nodes: dict[str, ManagedPipelineRunNode],
    *,
    now: datetime,
) -> None:
    for event in run_state.node_transition_events(before, run_nodes):
        emit_run_event(
            session,
            run,
            kind=event.kind,
            node_key=event.node_key,
            payload=event.payload,
            now=now,
        )
