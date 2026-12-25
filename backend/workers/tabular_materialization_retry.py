"""Preserve certified checkpoints through one transient database failure."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from contextlib import AbstractContextManager

from sqlalchemy.exc import DBAPIError
from sqlmodel import Session, select

from backend.core.db.lock_contention import is_lock_contention
from backend.core.runtime import RunLeaseLost
from backend.models.base import utcnow
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.modules.ontology.projection.async_runs import MaterializationCancelled
from backend.modules.ontology.projection.materialization_run_kind import MATERIALIZATION_RUN_KIND

_TIMEOUT_RETRY = "statement_timeout_retry"
_CONTENTION_RETRY = "lock_contention_retry"


def is_statement_timeout(exc: Exception) -> bool:
    """SQLSTATE 57014 also covers operator cancellation; require its DB reason."""
    if not isinstance(exc, DBAPIError):
        return False
    original = exc.orig
    diagnostic = getattr(original, "diag", None)
    return (
        getattr(original, "sqlstate", None) or getattr(original, "pgcode", None)
    ) == "57014" and getattr(
        diagnostic, "message_primary", None
    ) == "canceling statement due to statement timeout"


def preserve_database_retry(
    session_factory: Callable[[], AbstractContextManager[Session]],
    *,
    run_id: uuid.UUID,
    lease_token: uuid.UUID,
    error: Exception,
) -> bool:
    """Queue once after work rollback; never refund attempts or extend deadlines.

    Locking the run serializes this transition with claims and scratch reclamation.
    There is no terminal intermediate state for the reaper to observe. The normal
    recovery sweep owns dispatch; duplicate messages still use the execution fence.
    """
    if is_statement_timeout(error):
        retry_key = _TIMEOUT_RETRY
        reason = "Database statement timed out; retry queued"
    elif is_lock_contention(error):
        retry_key = _CONTENTION_RETRY
        reason = "Another database writer was busy; retry queued"
    else:
        return False
    with session_factory() as session:
        run = session.exec(
            select(TabularOntologyMaterializationRun)
            .where(TabularOntologyMaterializationRun.id == run_id)
            .with_for_update()
        ).one_or_none()
        if (
            run is None
            or run.lease_token != lease_token
            or run.status not in MATERIALIZATION_RUN_KIND.statuses.claimed
        ):
            raise RunLeaseLost(f"materialization {run_id} lease was superseded")
        if run.cancel_requested_at is not None:
            raise MaterializationCancelled("Materialization cancellation requested")
        now = utcnow()
        options = dict(run.execution_options or {})
        if (
            any(key in options for key in (_TIMEOUT_RETRY, _CONTENTION_RETRY))
            or run.attempt_count >= MATERIALIZATION_RUN_KIND.max_attempts
            or (run.deadline_at is not None and run.deadline_at <= now)
        ):
            return False
        options[retry_key] = {
            "attempt": run.attempt_count,
            "at": now.isoformat(),
            "stage": run.stage,
            "rows_processed": run.rows_processed,
            "phase_progress": run.phase_progress,
            "stage_timings": options.get("stage_timings"),
            "active_stage_started_at": (
                run.active_stage_started_at.isoformat() if run.active_stage_started_at else None
            ),
            "active_stage_heartbeat_at": (
                run.active_stage_heartbeat_at.isoformat() if run.active_stage_heartbeat_at else None
            ),
            **({"sqlstate": "57014"} if retry_key == _TIMEOUT_RETRY else {}),
            "error": str(error),
            "reason": reason,
        }
        run.execution_options = options
        run.status = "queued"
        run.stage = "queued"
        run.phase_progress = {}
        run.active_stage_started_at = None
        run.active_stage_heartbeat_at = None
        run.error = None
        run.completed_at = None
        run.failure_kind = None
        run.lease_token = None
        run.lease_expires_at = None
        run.dispatch_expires_at = None
        run.blocked_reason = None
        session.add(run)
        session.commit()
        return True
