"""Scheduled model catalog sync.

Runs ``sync_model_catalog`` on a worker every day and on demand from
Admin > Models, so ``llm_models`` tracks what every provider Lodge holds
platform credentials for actually offers. Each run writes one audit event
whose details are the change report the admin view reads back: models
added, retired, re-listed and updated, models that need pricing, pinned
models a provider stopped listing, and per-provider failures.
"""

from __future__ import annotations

import logging
from typing import Any

from sqlmodel import Session

from backend.core.llm.catalog_sync import raise_if_incomplete, sync_model_catalog
from backend.core.ops.audit_log import record_event
from backend.core.ops.scheduled_tasks.cancellation import (
    ScheduledTaskCancelled,
    raise_if_task_cancelled,
    report_task_progress,
)

logger = logging.getLogger(__name__)

MODEL_CATALOG_SYNC_TASK = "llm_models_sync_daily"
MODEL_CATALOG_SYNC_EVENT = "llm_models.sync"
_CANCELLED = "Model catalog sync cancelled by an operator."


def run_scheduled_model_catalog_sync(session: Session) -> None:
    """Sync the catalog, record the change report, then fail the run if anything failed."""

    def progress(phase: str, message: str, current: int, total: int) -> None:
        raise_if_task_cancelled(session, MODEL_CATALOG_SYNC_TASK, _CANCELLED)
        report_task_progress(
            session,
            MODEL_CATALOG_SYNC_TASK,
            phase=phase,
            message=message,
            current=current,
            total=total,
        )

    try:
        result: dict[str, Any] = sync_model_catalog(session, progress=progress)
    except ScheduledTaskCancelled:
        raise
    except Exception as exc:
        session.rollback()
        record_event(
            session=session,
            event_type=MODEL_CATALOG_SYNC_EVENT,
            outcome="failure",
            actor=None,
            actor_email="scheduler",
            target_type="llm_models",
            details={"error": f"{type(exc).__name__}: {exc}"},
        )
        raise

    logger.info("Model catalog sync complete: %s", result)
    record_event(
        session=session,
        event_type=MODEL_CATALOG_SYNC_EVENT,
        outcome="failure" if result["problems"] else "success",
        actor=None,
        actor_email="scheduler",
        target_type="llm_models",
        details=result,
    )
    raise_if_incomplete(result)


__all__ = [
    "MODEL_CATALOG_SYNC_EVENT",
    "MODEL_CATALOG_SYNC_TASK",
    "run_scheduled_model_catalog_sync",
]
