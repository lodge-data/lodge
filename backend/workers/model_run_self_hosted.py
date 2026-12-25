"""Lifecycle of a model run executed by a self-hosted runner.

Lodge never reaches the runner's host. Submission stages the run's inputs in
Lodge object storage and leaves the run ``provisioning`` in phase
``awaiting_runner``; a runner claims it over HTTPS (``runner_protocol``),
reports progress with heartbeats that renew its lease, uploads its outputs, and
completes it. This lane converges everything the runner cannot:

* a cancellation before any runner claimed the run ends it at once;
* a run no runner claims within ``model_runner_claim_timeout_seconds`` fails
  as ``runner_unavailable``;
* a claimed run whose lease lapses fails as ``runner_lost`` (it is never
  silently handed to another runner: the first one may still be running it);
* a run still reporting past its max runtime and grace fails;
* a run whose label belongs to a runner mapped to a Container Apps Job gets
  an ephemeral cloud runner (``model_run_cloud_runner``), which is stopped
  whenever the run fails or is cancelled;
* a completed run is finalized through the same path an Azure ML batch
  prediction uses, reading the runner's outputs from Lodge storage.

The host's cost is declared by its profile's hourly rate, so the accrued
estimate from the first heartbeat to completion is the actual cost.
"""

from __future__ import annotations

import logging
import math
import uuid
from datetime import datetime, timedelta
from typing import Any

from dramatiq.middleware import Interrupt
from sqlmodel import Session

import backend.workers.runtime as runtime
from backend.config import settings
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.base import utcnow
from backend.models.modeling.lifecycle import (
    ModelComputeProfile,
    ModelComputeProvider,
    ModelRun,
    ModelRunStatus,
)
from backend.modules.modeling.claim_lane import backoff_seconds, owned, release
from backend.modules.modeling.contracts import runner_label_of
from backend.modules.modeling.finalization import (
    DETERMINISTIC_FINALIZATION_ERRORS,
    finalize_succeeded_run,
)
from backend.modules.modeling.lifecycle_lanes import RUN_LIFECYCLE_LANE, schedule_successor
from backend.modules.modeling.runner_leases import lease_expired, runner_state
from backend.modules.modeling.runner_protocol import AWAITING_RUNNER
from backend.modules.modeling.self_hosted_staging import (
    RunOutputStaging,
    stage_self_hosted_inputs,
)
from backend.modules.object_storage import get_object_storage, project_storage_scope
from backend.workers.model_run_cloud_runner import (
    cloud_runner_step,
    configured_job,
    stop_cloud_runner,
)
from backend.workers.model_run_reconciliation import (
    TERMINAL_RUN_STATUSES,
    commit_run,
    estimated_cost,
    handoff_interrupted_submission,
)

logger = logging.getLogger(__name__)

#: Consecutive transient finalization failures before the run fails.
MAX_FINALIZATION_FAILURES = 10


def is_self_hosted_run(run_id: uuid.UUID) -> bool:
    with runtime.get_session() as session:
        run = session.get(ModelRun, run_id)
        return run is not None and run.provider == ModelComputeProvider.SELF_HOSTED.value


def _end(run: ModelRun, status: str, phase: str, message: str, now: datetime) -> None:
    run.status = status
    run.phase = phase
    run.completed_at = now
    run.progress = {**run.progress, "message": message}
    release(RUN_LIFECYCLE_LANE, run, None)


def _declare_cost(session: Session, run: ModelRun, now: datetime) -> None:
    """A runner's host is billed at its declared rate from start to completion."""

    if run.started_at is None:
        run.actual_cost_microusd = 0
        run.cost_reconciliation_status = "not_incurred"
    else:
        profile = session.get(ModelComputeProfile, run.compute_profile_id)
        cost = estimated_cost(run, profile, now) if profile is not None else 0
        run.accrued_cost_microusd = cost
        run.actual_cost_microusd = cost
        run.cost_reconciliation_status = "reconciled"
    run.cost_reconciled_at = now
    run.cost_next_attempt_at = None


def _fail(session: Session, run: ModelRun, code: str, message: str, now: datetime) -> None:
    stop_cloud_runner(run, now, code)
    run.terminal_error_code = code
    run.terminal_error_message = message
    _declare_cost(session, run, now)
    _end(run, ModelRunStatus.FAILED.value, "failed", message, now)


def _cancel(session: Session, run: ModelRun, phase: str, message: str, now: datetime) -> None:
    stop_cloud_runner(run, now, phase)
    _declare_cost(session, run, now)
    _end(run, ModelRunStatus.CANCELLED.value, phase, message, now)


def submit_self_hosted_run(run_id: uuid.UUID, token: str) -> None:
    """Stage the run's inputs and leave it for a runner to claim."""

    try:
        with runtime.get_session() as session:
            run = owned(session, RUN_LIFECYCLE_LANE, run_id, token)
            if run is None:
                return
            if run.status != ModelRunStatus.QUEUED.value:
                schedule_successor(session, RUN_LIFECYCLE_LANE, run, 0)
                session.add(run)
                commit_run(session)
                return
            now = utcnow()
            if run.cancel_requested_at is not None:
                _cancel(session, run, "cancelled_before_submission", "Model run cancelled", now)
                session.add(run)
                commit_run(session)
                return
            run.status = ModelRunStatus.PROVISIONING.value
            run.phase = "staging_inputs"
            run.progress = {"message": "Preparing the video and tables for a runner", "percent": 0}
            session.add(run)
            commit_run(session)
            from backend.modules.modeling.snapshot_inputs import prepare_run_inputs

            prepare_run_inputs(session, run)
            commit_run(session)
        with runtime.get_session() as session:
            run = owned(session, RUN_LIFECYCLE_LANE, run_id, token)
            if run is None or run.status in TERMINAL_RUN_STATUSES:
                return
            with project_storage_scope(run.tenant_id, run.project_id):
                from backend.modules.modeling.snapshot_access import require_run

                require_run(session, run)
                staged = stage_self_hosted_inputs(session, run)
                require_run(session, run)
            now = utcnow()
            label = runner_label_of(str(run.run_spec["compute"]["environment_id"]))
            run.provider_state = {
                **run.provider_state,
                **staged,
                "runner_label": label,
                "awaiting_since": now.isoformat(),
            }
            if run.cancel_requested_at is not None:
                _cancel(session, run, "cancelled_before_claim", "Model run cancelled", now)
            else:
                run.phase = AWAITING_RUNNER
                run.progress = {"message": "Waiting for a GPU runner", "percent": 0}
                # A cloud runner starts in the lifecycle's next step, never here,
                # so a retried submission cannot start a second one.
                delay = 0 if configured_job(session, run) else _next_check_delay(run, now)
                schedule_successor(session, RUN_LIFECYCLE_LANE, run, delay)
            session.add(run)
            commit_run(session)
    except Interrupt as exc:
        handoff_interrupted_submission(run_id, token, exc)
        raise
    except Exception as exc:
        logger.exception("Failed to stage self-hosted model run %s", run_id)
        with runtime.get_session() as session:
            run = owned(session, RUN_LIFECYCLE_LANE, run_id, token)
            if run is None or run.status in TERMINAL_RUN_STATUSES:
                return
            _fail(
                session, run, "input_staging_failed", f"Inputs could not be staged: {exc}", utcnow()
            )
            session.add(run)
            commit_run(session)


def _awaiting_since(run: ModelRun) -> datetime | None:
    value = run.provider_state.get("awaiting_since")
    return datetime.fromisoformat(value) if isinstance(value, str) else None


def _next_check_delay(run: ModelRun, now: datetime) -> int:
    state = runner_state(run)
    if state:
        deadline = datetime.fromisoformat(state["lease_expires_at"])
        if run.started_at is not None:
            deadline = min(
                deadline,
                run.started_at
                + timedelta(
                    seconds=run.max_runtime_seconds + settings.model_runner_runtime_grace_seconds
                ),
            )
    else:
        deadline = (_awaiting_since(run) or now) + timedelta(
            seconds=settings.model_runner_claim_timeout_seconds
        )
    return max(5, math.ceil((deadline - now).total_seconds()))


def _finalize(session: Session, run: ModelRun, now: datetime) -> None:
    with (
        project_storage_scope(run.tenant_id, run.project_id),
        selected_branch_scope(run.project_branch_id),
    ):
        finalize_succeeded_run(session, run=run, staging=RunOutputStaging(get_object_storage()))
    _declare_cost(session, run, now)
    run.progress = {**run.progress, "percent": 100}
    _end(run, ModelRunStatus.SUCCEEDED.value, "runner_completed", "Results are ready", now)


def _apply_outcome(session: Session, run: ModelRun, outcome: dict[str, Any], now: datetime) -> None:
    status = outcome.get("status")
    message = str(outcome.get("error_message") or "")
    if status == "succeeded":
        _finalize(session, run, now)
    elif status == "cancelled":
        _cancel(session, run, "cancelled", message or "Model run cancelled", now)
    else:
        _fail(session, run, "runner_failed", message or "The runner reported a failure", now)


def _converge(session: Session, run: ModelRun, now: datetime) -> bool:
    """Apply what the run's state decides; True when this call ended or rescheduled the run."""

    state = runner_state(run)
    outcome = state.get("outcome") if state else None
    if isinstance(outcome, dict):
        _apply_outcome(session, run, outcome["report"], now)
        return True
    claimed = bool(state)
    if not claimed and run.phase == "staging_inputs":
        # A submission that died while staging: stage again from the start.
        run.status = ModelRunStatus.QUEUED.value
        run.phase = "submission_interrupted"
        run.progress = {**run.progress, "message": "Preparing inputs again"}
        schedule_successor(session, RUN_LIFECYCLE_LANE, run, 0)
        return True
    if not claimed:
        return _converge_unclaimed(session, run, now)
    if run.cancel_requested_at is not None and now - run.cancel_requested_at > timedelta(
        seconds=settings.model_runner_lease_seconds
    ):
        # The runner had a lease period to report the cancellation itself.
        stop_cloud_runner(run, now, "cancel_requested")
    if lease_expired(state, now):
        name = state.get("runner_name") or "The runner"
        if run.cancel_requested_at is not None:
            _cancel(session, run, "cancelled", f"{name} stopped reporting after cancellation", now)
        else:
            _fail(
                session,
                run,
                "runner_lost",
                f"{name} stopped reporting progress and its lease expired. "
                "The run was not handed to another runner.",
                now,
            )
        return True
    limit = run.max_runtime_seconds + settings.model_runner_runtime_grace_seconds
    if run.started_at is not None and now - run.started_at > timedelta(seconds=limit):
        _fail(
            session,
            run,
            "max_runtime_exceeded",
            f"The run exceeded its maximum runtime of {run.max_runtime_seconds} seconds",
            now,
        )
        return True
    return False


def _converge_unclaimed(session: Session, run: ModelRun, now: datetime) -> bool:
    if run.cancel_requested_at is not None:
        _cancel(session, run, "cancelled_before_claim", "Model run cancelled", now)
        return True
    since = _awaiting_since(run)
    timeout = timedelta(seconds=settings.model_runner_claim_timeout_seconds)
    if since is not None and now - since > timeout:
        _fail(
            session,
            run,
            "runner_unavailable",
            f"No runner with label {run.provider_state.get('runner_label')!r} claimed the "
            f"run within {settings.model_runner_claim_timeout_seconds} seconds",
            now,
        )
        return True
    verdict = cloud_runner_step(session, run, now)
    if verdict is None:
        return False
    if verdict.failure is not None:
        _fail(session, run, *verdict.failure, now)
    else:
        delay = min(verdict.delay_seconds, _next_check_delay(run, now))
        schedule_successor(session, RUN_LIFECYCLE_LANE, run, delay)
    return True


def _retry_finalization(run_id: uuid.UUID, token: str, exc: BaseException) -> None:
    with runtime.get_session() as session:
        run = owned(session, RUN_LIFECYCLE_LANE, run_id, token)
        if run is None or run.status in TERMINAL_RUN_STATUSES:
            return
        failures = int(run.progress.get("finalization_failures") or 0) + 1
        if failures >= MAX_FINALIZATION_FAILURES:
            _fail(
                session,
                run,
                "model_finalization_failed",
                f"Results could not be saved after {failures} attempts: {exc}",
                utcnow(),
            )
        else:
            run.progress = {
                **run.progress,
                "message": "Saving results again after an error",
                "finalization_failures": failures,
                "finalization_error": str(exc),
            }
            delay = backoff_seconds(
                failures,
                None,
                base_seconds=settings.model_runner_poll_interval_seconds,
                cap_seconds=settings.model_azure_reconcile_max_backoff_seconds,
            )
            schedule_successor(session, RUN_LIFECYCLE_LANE, run, delay)
        session.add(run)
        commit_run(session)


def reconcile_self_hosted_run(run_id: uuid.UUID, token: str) -> None:
    """Converge lease, cancellation, timeouts, and completion for one run."""

    try:
        with runtime.get_session() as session:
            run = owned(session, RUN_LIFECYCLE_LANE, run_id, token)
            if run is None:
                return
            if run.status in TERMINAL_RUN_STATUSES:
                release(RUN_LIFECYCLE_LANE, run, None)
                session.add(run)
                commit_run(session)
                return
            now = utcnow()
            if not _converge(session, run, now) and run.status not in TERMINAL_RUN_STATUSES:
                profile = session.get(ModelComputeProfile, run.compute_profile_id)
                if profile is not None:
                    run.accrued_cost_microusd = estimated_cost(run, profile, now)
                schedule_successor(session, RUN_LIFECYCLE_LANE, run, _next_check_delay(run, now))
            session.add(run)
            commit_run(session)
    except Interrupt:
        _retry_after_interrupt(run_id, token)
        raise
    except DETERMINISTIC_FINALIZATION_ERRORS as exc:
        logger.exception("Self-hosted model run %s output cannot be finalized", run_id)
        with runtime.get_session() as session:
            run = owned(session, RUN_LIFECYCLE_LANE, run_id, token)
            if run is None or run.status in TERMINAL_RUN_STATUSES:
                return
            _fail(
                session,
                run,
                "model_finalization_failed",
                f"Could not finalize model run output ({type(exc).__name__}): {exc}",
                utcnow(),
            )
            session.add(run)
            commit_run(session)
    except Exception as exc:
        logger.exception("Failed to reconcile self-hosted model run %s", run_id)
        _retry_finalization(run_id, token, exc)


def _retry_after_interrupt(run_id: uuid.UUID, token: str) -> None:
    try:
        with runtime.get_session() as session:
            run = owned(session, RUN_LIFECYCLE_LANE, run_id, token)
            if run is None or run.status in TERMINAL_RUN_STATUSES:
                return
            schedule_successor(
                session, RUN_LIFECYCLE_LANE, run, settings.model_runner_poll_interval_seconds
            )
            session.add(run)
            commit_run(session)
    except Exception:
        logger.exception("Failed to persist interrupted self-hosted run handoff %s", run_id)


__all__ = [
    "AWAITING_RUNNER",
    "is_self_hosted_run",
    "reconcile_self_hosted_run",
    "submit_self_hosted_run",
]
