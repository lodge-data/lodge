"""Failure persistence for contract-backed identity-resolution runs."""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import inspect
from sqlmodel import Session

from backend.core.ops._text_redact import redact_text
from backend.core.public_errors import INTERNAL, advice_for_kind, looks_raw, public_error_text
from backend.core.runtime.transient import failure_record
from backend.models.base import utcnow
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_RUN_CANCELLED,
    RESOLUTION_RUN_CANCELLING,
    RESOLUTION_RUN_FAILED,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.modules.ontology.identity_resolution.runs.cycle_child_lifecycle import (
    terminalize_active_cycle_children,
)
from backend.modules.ontology.identity_resolution.runs.run_events import (
    publish_resolution_run_terminal_event,
)

logger = logging.getLogger(__name__)


def persist_cancelled_resolution_run(session: Session, *, run: EntityResolutionRun) -> None:
    """Durable cancelled status after a cooperative cancel aborts the pipeline.

    Mirrors the failure path's partial-work semantics: the pipeline transaction
    rolls back. Embeddings, identifier-claim backfills, and streamed terminal
    decisions commit per batch and deliberately survive because they are
    idempotent and reused by the next run. Retained candidates and graph changes
    remain transactional. The run row -- committed before the pipeline started
    (worker path) -- is then marked cancelled. Cancellation is an operator
    decision, not an error, so ``error_text`` stays empty.
    """

    run_id = run.id
    try:
        session.rollback()
    except Exception:
        logger.exception(
            "Failed to roll back cancelled identity-resolution transaction for run_id=%s",
            run_id,
        )
        return
    cancelled_run = session.get(EntityResolutionRun, run_id)
    if cancelled_run is None:
        logger.warning("Cancelled identity-resolution run %s not found after rollback", run_id)
        return
    _persist_cancelled_after_rollback(session, run=cancelled_run)


def _persist_cancelled_after_rollback(session: Session, *, run: EntityResolutionRun) -> None:
    try:
        run.status = RESOLUTION_RUN_CANCELLED
        run.completed_at = utcnow()
        terminalize_active_cycle_children(
            session,
            root_run=run,
            status=RESOLUTION_RUN_CANCELLED,
            error_text=None,
        )
        publish_resolution_run_terminal_event(session, run=run)
        session.commit()
    except Exception:
        session.rollback()
        logger.exception(
            "Failed to persist identity-resolution cancelled status for run_id=%s",
            run.id,
        )


def persist_failed_resolution_run(
    session: Session,
    *,
    run: EntityResolutionRun,
    error: BaseException,
) -> None:
    """Best-effort durable failed status after a resolution transaction aborts.

    An operator cancel the pipeline could not observe cooperatively -- the
    statement was interrupted from outside and surfaced as a driver error --
    is still a cancel: when the durable row already says ``cancelling`` the
    run is persisted as cancelled, not failed.
    """

    state = inspect(run)
    identity = state.identity if state is not None else None
    run_id = identity[0] if identity else run.__dict__.get("id")
    failure = _failure_record(error)
    interrupting_error = f"{failure['type']}: {failure['message']}"
    error_text = _failure_reason(error)
    # repr keeps a multi-line driver message on one line, so it cannot forge log lines.
    logger.warning("Identity-resolution run %s failed: %r", run_id, interrupting_error)
    try:
        session.rollback()
    except Exception:
        logger.exception(
            "Failed to roll back aborted identity-resolution transaction for run_id=%s",
            run_id,
        )
        return

    snapshot = _run_snapshot(run)
    snapshot["metadata_json"]["failure"] = failure

    try:
        failed_run = session.get(EntityResolutionRun, snapshot["id"])
        if failed_run is not None and failed_run.status == RESOLUTION_RUN_CANCELLING:
            # ``error_text`` stays empty (a cancel is not an error) but the
            # interrupting exception is kept for audit: a real bug racing a
            # cancel must not be erased by the cancel winning the status.
            failed_run.metadata_json = {
                **dict(failed_run.metadata_json or {}),
                "cancel_interrupted_error": interrupting_error,
            }
            _persist_cancelled_after_rollback(session, run=failed_run)
            return
        if failed_run is None:
            if session.get(EntityResolutionContract, snapshot["contract_id"]) is None:
                logger.warning(
                    "Skipping failed identity-resolution run persistence because "
                    "contract_id=%s is not durable after rollback; run_id=%s; error=%s",
                    snapshot["contract_id"],
                    snapshot["id"],
                    error_text,
                )
                session.rollback()
                return
            failed_run = EntityResolutionRun(**snapshot)
            session.add(failed_run)
        else:
            # Worker path: the running row survived the rollback (it was
            # committed at queued->running). The in-memory run carried
            # pipeline metadata (candidate_summary, stage timings) merged
            # before the abort - without this, the failed card shows only
            # start metadata.
            failed_run.metadata_json = snapshot["metadata_json"]
            failed_run.counts = snapshot["counts"]
        failed_run.status = RESOLUTION_RUN_FAILED
        failed_run.completed_at = utcnow()
        failed_run.error_text = error_text
        terminalize_active_cycle_children(
            session,
            root_run=failed_run,
            status=RESOLUTION_RUN_FAILED,
            error_text=error_text,
        )
        publish_resolution_run_terminal_event(session, run=failed_run)
        session.commit()
    except Exception:
        session.rollback()
        logger.exception(
            "Failed to persist identity-resolution failed status for run_id=%s",
            snapshot["id"],
        )


def _run_snapshot(run: EntityResolutionRun) -> dict[str, Any]:
    return {
        "id": run.id,
        "tenant_id": run.tenant_id,
        "project_id": run.project_id,
        "contract_id": run.contract_id,
        "contract_version": run.contract_version,
        "entity_type_name": run.entity_type_name,
        "status": RESOLUTION_RUN_FAILED,
        "engine": run.engine,
        "started_at": run.started_at,
        "completed_at": utcnow(),
        "created_by": run.created_by,
        "counts": dict(run.counts or {}),
        "metadata_json": dict(run.metadata_json or {}),
    }


def _failure_record(error: BaseException) -> dict[str, Any]:
    """What went wrong, for operators: the run's ``failure`` metadata and the log."""
    record = failure_record(error)
    record["message"] = redact_text(strip_sql_context(record["message"]))
    return record


def _failure_reason(error: BaseException) -> str:
    """The sentence ``error_text`` stores and Run health shows.

    Lodge's own errors are written for people and are kept as written. Any
    other error (a driver, pool or library exception) becomes plain advice;
    its type and message stay in the log and the run's ``failure`` metadata.
    """
    # The full text, wrapper included: it names the driver error class that
    # tells a correctable database error from an internal one.
    text = redact_text(strip_sql_context(str(error))).strip()
    if looks_raw(text):
        return public_error_text(text)
    if text and type(error).__module__.startswith("backend."):
        return text
    return advice_for_kind(f"{type(error).__name__}: {text}") or INTERNAL


def strip_sql_context(message: str) -> str:
    """Drop the ``LINE n: ...`` / caret echo Postgres appends to an error.

    That echo replays the failing statement fragment verbatim, which is both
    noise and a leak in any message persisted onto a row an operator or an
    agent reads back.
    """

    lines = []
    for line in message.splitlines():
        stripped = line.strip()
        if line.lstrip().startswith("LINE ") or stripped.startswith("^"):
            continue
        lines.append(line)
    return "\n".join(lines)


__all__ = [
    "persist_cancelled_resolution_run",
    "persist_failed_resolution_run",
    "strip_sql_context",
]
