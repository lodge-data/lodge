"""Claimed attempts, observations and durable outcomes for the model run lifecycle lane.

Every write here goes through ``owned``: it happens only while the attempt
still holds the run's lifecycle token (see
``backend.modules.modeling.lifecycle_lanes``), and it releases the run with the
time the recovery sweep should dispatch it next.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime
from typing import Any

from dramatiq.middleware import Interrupt
from sqlmodel import Session

import backend.workers.runtime as runtime
from backend.config import settings
from backend.models.base import utcnow
from backend.models.modeling.lifecycle import ModelComputeProfile, ModelRun, ModelRunStatus
from backend.modules.modeling.azure_ml import AzureMLRequestError
from backend.modules.modeling.claim_lane import (
    backoff_seconds,
    commit_and_send,
    is_auth_rejection,
    is_transient_azure_status,
    owned,
    release,
)
from backend.modules.modeling.cost_reconciliation import first_attempt_at
from backend.modules.modeling.lifecycle_lanes import RUN_LIFECYCLE_LANE, schedule_successor

logger = logging.getLogger(__name__)

TERMINAL_RUN_STATUSES = frozenset(
    {
        ModelRunStatus.SUCCEEDED.value,
        ModelRunStatus.FAILED.value,
        ModelRunStatus.CANCELLED.value,
    }
)


def commit_run(session: Session) -> None:
    """Commit, then enqueue any successor this transaction handed the run to."""

    from backend.workers import modeling as dispatcher

    commit_and_send(
        session,
        lambda successor: dispatcher.send_model_run_message(
            successor.row_id,
            successor.status,
            successor.token,
            delay_seconds=successor.delay_seconds,
        ),
    )


def _mark_failed(
    run: ModelRun, code: str, message: str, *, provider_not_created: bool = False
) -> None:
    run.status = ModelRunStatus.FAILED.value
    run.phase = "failed"
    run.completed_at = utcnow()
    run.terminal_error_code = code
    run.terminal_error_message = message
    if provider_not_created:
        run.provider_job_id = None
    if run.provider_job_id is None:
        run.actual_cost_microusd = 0
        run.cost_reconciliation_status = "not_incurred"
        run.cost_reconciled_at = utcnow()
    else:
        run.cost_reconciliation_status = "pending"
        run.cost_next_attempt_at = first_attempt_at(run.completed_at)
    run.progress = {**run.progress, "message": "Model run failed"}
    release(RUN_LIFECYCLE_LANE, run, None)


def cancel_absent_provider_run(run_id: uuid.UUID, token: str) -> None:
    with runtime.get_session() as session:
        run = owned(session, RUN_LIFECYCLE_LANE, run_id, token)
        if run is None or run.status in TERMINAL_RUN_STATUSES:
            return
        run.status = ModelRunStatus.CANCELLED.value
        run.phase = "cancelled_before_submission"
        run.completed_at = utcnow()
        run.provider_job_id = None
        run.actual_cost_microusd = 0
        run.cost_reconciliation_status = "not_incurred"
        run.cost_reconciled_at = utcnow()
        run.progress = {**run.progress, "message": "Model run cancelled"}
        release(RUN_LIFECYCLE_LANE, run, None)
        session.add(run)
        commit_run(session)


def azure_status(payload: dict[str, Any]) -> str:
    properties = payload.get("properties")
    if not isinstance(properties, dict):
        return "Unknown"
    return str(properties.get("status") or "Unknown")


def estimated_cost(run: ModelRun, profile: ModelComputeProfile, now: datetime) -> int:
    if run.started_at is None:
        return 0
    elapsed_seconds = max(0, int((now - run.started_at).total_seconds()))
    return min(
        run.reserved_cost_microusd,
        (profile.hourly_rate_microusd * run.requested_instances * elapsed_seconds + 3599) // 3600,
    )


def fail_run(
    run_id: uuid.UUID,
    token: str,
    code: str,
    exc: BaseException,
    *,
    provider_not_created: bool = False,
) -> None:
    with runtime.get_session() as session:
        run = owned(session, RUN_LIFECYCLE_LANE, run_id, token)
        if run is None or run.status in TERMINAL_RUN_STATUSES:
            return
        _mark_failed(run, code, str(exc), provider_not_created=provider_not_created)
        session.add(run)
        commit_run(session)


def retry_reconciliation(
    run_id: uuid.UUID,
    token: str,
    exc: BaseException,
    *,
    count_failure: bool = True,
) -> None:
    """Schedule the next Azure status check after a failed one, or end the run.

    Failures back off with jitter from the poll interval up to
    ``model_azure_reconcile_max_backoff_seconds``, never sooner than Azure's
    ``Retry-After``. Azure refusing the caller's identity, or
    ``model_azure_reconcile_max_failures`` consecutive failures, ends the run
    ``failed`` with the error recorded; Azure ML still stops a job that is
    running at its own runtime limit, and billed cost is still reconciled.
    """

    with runtime.get_session() as session:
        run = owned(session, RUN_LIFECYCLE_LANE, run_id, token)
        if run is None or run.status in TERMINAL_RUN_STATUSES:
            return
        failures = int(run.progress.get("reconcile_failures") or 0)
        if count_failure:
            failures += 1
        max_failures = settings.model_azure_reconcile_max_failures
        if count_failure and (is_auth_rejection(exc) or failures >= max_failures):
            denied = is_auth_rejection(exc)
            _mark_failed(
                run,
                "azure_status_check_denied" if denied else "azure_status_check_exhausted",
                (
                    f"Azure refused the run status check: {exc}"
                    if denied
                    else f"Azure status check failed {failures} times in a row: {exc}"
                ),
            )
            run.progress = {**run.progress, "reconcile_failures": failures}
            session.add(run)
            commit_run(session)
            logger.error("Model run %s status checks ended: %s", run_id, exc)
            return
        poll = settings.model_azure_poll_interval_seconds
        delay = (
            backoff_seconds(
                failures,
                getattr(exc, "retry_after_seconds", None),
                base_seconds=poll,
                cap_seconds=settings.model_azure_reconcile_max_backoff_seconds,
            )
            if count_failure
            else poll
        )
        run.phase = "provider_reconciliation_pending"
        run.progress = {
            **run.progress,
            "message": "Azure state check pending; retrying",
            "reconcile_failures": failures,
            "reconcile_error": str(exc),
            "reconciliation_policy": "bounded_retry",
        }
        schedule_successor(session, RUN_LIFECYCLE_LANE, run, delay)
        session.add(run)
        commit_run(session)


def handoff_interrupted_reconciliation(run_id: uuid.UUID, token: str, exc: Interrupt) -> None:
    try:
        retry_reconciliation(run_id, token, exc, count_failure=False)
    except Exception:
        logger.exception("Failed to persist interrupted model run handoff %s", run_id)


def handoff_interrupted_submission(run_id: uuid.UUID, token: str, exc: Interrupt) -> None:
    """Resume pre-provider work, but only reconcile once provider submission could exist."""

    try:
        with runtime.get_session() as session:
            run = owned(session, RUN_LIFECYCLE_LANE, run_id, token)
            if run is None or run.status in TERMINAL_RUN_STATUSES:
                return
            provider_submission_started = run.provider_job_id is not None
            if not provider_submission_started:
                run.status = ModelRunStatus.QUEUED.value
                run.phase = "submission_interrupted"
                run.progress = {
                    **run.progress,
                    "message": "Submission interrupted before provider call; retrying",
                }
                schedule_successor(session, RUN_LIFECYCLE_LANE, run, 0)
                session.add(run)
                commit_run(session)
        if provider_submission_started:
            retry_reconciliation(run_id, token, exc, count_failure=False)
    except Exception:
        logger.exception("Failed to persist interrupted model submission handoff %s", run_id)


__all__ = [
    "commit_run",
    "TERMINAL_RUN_STATUSES",
    "azure_status",
    "cancel_absent_provider_run",
    "estimated_cost",
    "fail_run",
    "handoff_interrupted_reconciliation",
    "handoff_interrupted_submission",
    "retry_reconciliation",
]


def _job_name(run_id: uuid.UUID) -> str:
    return f"lodge-{str(run_id)}"


def _ambiguous_create_error(exc: BaseException) -> bool:
    if not isinstance(exc, AzureMLRequestError):
        return True
    return is_transient_azure_status(exc.status_code)
