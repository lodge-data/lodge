"""Ephemeral cloud runners for self-hosted model runs, on Azure Container Apps Jobs.

A self-hosted run waits in ``awaiting_runner`` until a runner with its label
claims it. ``model_runner_aca_jobs`` maps a registered runner to a manually
triggered Container Apps Job that carries that runner's token. When an enabled
mapped runner of the run's own tenant has the run's label, the run's lifecycle
starts one execution of its Job. The execution is the ordinary runner
(``lodge_runner_host --once``): it claims one run over the runner protocol,
runs it, and exits. Provider and protocol are unchanged; this module only
starts, watches, and stops the execution, recording it under
``provider_state["cloud_runner"]``.

* A run is never given a second execution while its recorded one may still
  claim it, so a retried lifecycle step cannot start a duplicate.
* An execution that ended without the run being claimed fails the run at once
  (``cloud_runner_exited_without_claim``), instead of after the claim timeout.
  The one exception is an execution that exited cleanly: it claimed another
  waiting run with the same label (``--once`` claims the oldest), so this run
  gets a fresh execution, at most ``MAX_EXECUTION_STARTS`` in all.
* Azure throttling, server errors, and network failures are retried with the
  lane's backoff up to ``model_azure_reconcile_max_failures``; any other refusal
  ends the run with the error.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlmodel import Session, col, select

from backend.config import settings
from backend.models.modeling.lifecycle import ModelRun
from backend.models.modeling.runners import ModelComputeRunner
from backend.modules.modeling.azure_container_apps_arm import (
    AzureContainerAppsConfigurationError,
    AzureContainerAppsRequestError,
)
from backend.modules.modeling.azure_container_apps_jobs import (
    AzureContainerAppsJobsClient,
    shared_jobs_client,
)
from backend.modules.modeling.claim_lane import backoff_seconds, is_transient_azure_status

logger = logging.getLogger(__name__)

CLOUD_RUNNER = "cloud_runner"
#: Executions one run may start; only a clean exit that left the run unclaimed
#: (it claimed an older run with the same label) earns another.
MAX_EXECUTION_STARTS = 3
#: How often a running execution's Azure status is read while its run waits
#: for a claim; the claim itself is checked at the lane's poll interval.
STATUS_INTERVAL_SECONDS = 60
#: Status recorded when Azure no longer knows the execution.
EXECUTION_NOT_FOUND = "NotFound"
#: Statuses after which the execution's replica no longer runs.
ENDED_EXECUTION_STATUSES = frozenset({"Succeeded", "Failed", "Stopped", EXECUTION_NOT_FOUND})


@dataclass(frozen=True)
class CloudRunnerVerdict:
    """The run fails with ``failure`` (code, message), or is checked again after a delay."""

    failure: tuple[str, str] | None = None
    delay_seconds: int = 0


def jobs_client() -> AzureContainerAppsJobsClient:
    return shared_jobs_client(
        settings.model_azure_subscription_id,
        settings.model_azure_resource_group,
        settings.model_serving_azure_api_version,
    )


def configured_job(session: Session, run: ModelRun) -> str | None:
    """The Job of an enabled mapped runner of the run's tenant with the run's label."""

    mapping: dict[str, str] = settings.model_runner_aca_jobs
    label = run.provider_state.get("runner_label")
    if not mapping or not isinstance(label, str):
        return None
    runner_id = session.exec(
        select(ModelComputeRunner.id)
        .where(
            col(ModelComputeRunner.id).in_([uuid.UUID(key) for key in mapping]),
            ModelComputeRunner.tenant_id == run.tenant_id,
            col(ModelComputeRunner.enabled).is_(True),
            col(ModelComputeRunner.labels).contains([label]),
        )
        .order_by(col(ModelComputeRunner.id))
        .limit(1)
    ).first()
    return mapping[str(runner_id)] if runner_id is not None else None


def _state(run: ModelRun) -> dict[str, Any]:
    state = run.provider_state.get(CLOUD_RUNNER)
    return dict(state) if isinstance(state, dict) else {}


def _record(run: ModelRun, state: dict[str, Any]) -> None:
    run.provider_state = {**run.provider_state, CLOUD_RUNNER: state}


def _retryable(exc: BaseException) -> bool:
    if isinstance(exc, AzureContainerAppsConfigurationError):
        return False
    if isinstance(exc, AzureContainerAppsRequestError):
        return is_transient_azure_status(exc.status_code)
    # Network, timeout, and credential failures do not prove Azure refused the call.
    return True


def _after_error(
    run: ModelRun, state: dict[str, Any], code: str, action: str, exc: Exception
) -> CloudRunnerVerdict:
    message = f"Could not {action} for job {state['job']!r}: {exc}"
    if not _retryable(exc):
        logger.error("Model run %s: %s", run.id, message)
        return CloudRunnerVerdict(failure=(code, message))
    failures = int(state.get("failures") or 0) + 1
    logger.warning("Model run %s: %s (attempt %d)", run.id, message, failures, exc_info=exc)
    if failures >= settings.model_azure_reconcile_max_failures:
        return CloudRunnerVerdict(failure=(code, f"{message} (after {failures} attempts)"))
    _record(run, {**state, "failures": failures, "last_error": message})
    delay = backoff_seconds(
        failures,
        getattr(exc, "retry_after_seconds", None),
        base_seconds=settings.model_runner_poll_interval_seconds,
        cap_seconds=settings.model_azure_reconcile_max_backoff_seconds,
    )
    return CloudRunnerVerdict(delay_seconds=delay)


def _start(run: ModelRun, state: dict[str, Any], now: datetime) -> CloudRunnerVerdict:
    try:
        execution = jobs_client().start_execution(state["job"])
    except Exception as exc:
        return _after_error(run, state, "cloud_runner_start_failed", "start a cloud runner", exc)
    _record(
        run,
        {
            "job": state["job"],
            "execution": execution,
            "starts": int(state.get("starts") or 0) + 1,
            "checked_at": now.isoformat(),
        },
    )
    logger.info("Model run %s started cloud runner %s/%s", run.id, state["job"], execution)
    run.progress = {**run.progress, "message": "Starting a cloud GPU runner"}
    return CloudRunnerVerdict(delay_seconds=settings.model_runner_poll_interval_seconds)


def _execution_status(job: str, execution: str) -> str:
    try:
        return jobs_client().get_execution_status(job, execution)
    except AzureContainerAppsRequestError as exc:
        if exc.status_code == 404:
            return EXECUTION_NOT_FOUND
        raise


def _status_due(state: dict[str, Any], now: datetime) -> bool:
    checked_at = state.get("checked_at")
    if not isinstance(checked_at, str):
        return True
    return now - datetime.fromisoformat(checked_at) >= timedelta(seconds=STATUS_INTERVAL_SECONDS)


def _watch(
    session: Session, run: ModelRun, state: dict[str, Any], now: datetime
) -> CloudRunnerVerdict:
    poll = CloudRunnerVerdict(delay_seconds=settings.model_runner_poll_interval_seconds)
    if not _status_due(state, now):
        return poll
    execution = str(state["execution"])
    try:
        status = _execution_status(state["job"], execution)
    except Exception as exc:
        return _after_error(
            run, state, "cloud_runner_status_failed", f"read cloud runner {execution}", exc
        )
    state = {key: value for key, value in state.items() if key != "last_error"}
    state.update(status=status, failures=0, checked_at=now.isoformat())
    _record(run, state)
    if status not in ENDED_EXECUTION_STATUSES:
        return poll
    starts = int(state.get("starts") or 0)
    job = configured_job(session, run) if status == "Succeeded" else None
    if job is not None and starts < MAX_EXECUTION_STARTS:
        return _start(run, {**state, "job": job}, now)
    return CloudRunnerVerdict(
        failure=(
            "cloud_runner_exited_without_claim",
            f"Cloud runner execution {execution} of job {state['job']!r} ended ({status}) "
            f"without claiming the run after {starts} start(s). Its logs in Azure say why.",
        )
    )


def cloud_runner_step(session: Session, run: ModelRun, now: datetime) -> CloudRunnerVerdict | None:
    """Start or watch the cloud runner of an unclaimed run; None when no runner Job applies."""

    state = _state(run)
    if state.get("execution"):
        return _watch(session, run, state, now)
    job = configured_job(session, run)
    if job is None:
        return None
    return _start(run, {**state, "job": job}, now)


def stop_cloud_runner(run: ModelRun, now: datetime, reason: str) -> None:
    """Ask Azure to stop the run's execution once; a failure is logged and recorded."""

    state = _state(run)
    job, execution = state.get("job"), state.get("execution")
    if (
        not job
        or not execution
        or state.get("stop_requested_at")
        or state.get("status") in ENDED_EXECUTION_STATUSES
    ):
        return
    stopped = {**state, "stop_requested_at": now.isoformat(), "stop_reason": reason}
    try:
        jobs_client().stop_execution(job, execution)
    except Exception as exc:
        logger.error(
            "Could not stop cloud runner %s/%s of model run %s (%s); it ends at its replica "
            "timeout: %s",
            job,
            execution,
            run.id,
            reason,
            exc,
            exc_info=exc,
        )
        stopped["stop_error"] = str(exc)
    _record(run, stopped)


__all__ = [
    "CLOUD_RUNNER",
    "ENDED_EXECUTION_STATUSES",
    "MAX_EXECUTION_STARTS",
    "STATUS_INTERVAL_SECONDS",
    "CloudRunnerVerdict",
    "cloud_runner_step",
    "configured_job",
    "jobs_client",
    "stop_cloud_runner",
]
