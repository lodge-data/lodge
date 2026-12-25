"""A self-hosted run on a label served by a runner Job starts, watches, and stops one cloud runner.

The lifecycle convergence is exercised directly on an in-memory run with a fake
Azure Container Apps Jobs client; no database or network is involved. Which
runner's Job applies (tenant, enabled, label) is a database query covered in
``backend/tests/api/modeling/test_model_runner_cloud_launch.py``; here it is replaced.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest

from backend.config import settings
from backend.models.modeling.lifecycle import ModelRun
from backend.modules.modeling.azure_container_apps_arm import (
    AzureContainerAppsConfigurationError,
    AzureContainerAppsRequestError,
)
from backend.modules.modeling.runner_protocol import AWAITING_RUNNER
from backend.tests.support.model_runner_fixtures import FakeJobs
from backend.workers import model_run_cloud_runner, model_run_self_hosted

LABEL = "gpu-t4"
JOB = "lodge-model-runner-gpu"
EXECUTION = f"{JOB}-exec1"
NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
STATUS_DUE = timedelta(seconds=model_run_cloud_runner.STATUS_INTERVAL_SECONDS)


class FakeSession:
    def get(self, model: Any, row_id: Any) -> None:
        return None


@pytest.fixture
def jobs(fake_jobs: FakeJobs, monkeypatch: pytest.MonkeyPatch) -> FakeJobs:
    configured: dict[str, str | None] = {LABEL: JOB}
    monkeypatch.setattr(
        model_run_cloud_runner,
        "configured_job",
        lambda _session, run: configured.get(run.provider_state.get("runner_label")),
    )
    monkeypatch.setattr(settings, "model_runner_poll_interval_seconds", 15)
    monkeypatch.setattr(settings, "model_azure_reconcile_max_failures", 3)
    fake_jobs.configured = configured  # type: ignore[attr-defined]
    return fake_jobs


@pytest.fixture
def scheduled(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    delays: list[float] = []
    monkeypatch.setattr(
        model_run_self_hosted,
        "schedule_successor",
        lambda _session, _lane, _run, delay: delays.append(delay),
    )
    return delays


def _waiting_run(label: str = LABEL, **provider_state: Any) -> ModelRun:
    return ModelRun(
        id=uuid.uuid4(),
        status="provisioning",
        phase=AWAITING_RUNNER,
        max_runtime_seconds=3600,
        progress={"message": "Waiting for a GPU runner", "percent": 0},
        provider_state={
            "runner_label": label,
            "awaiting_since": (NOW - timedelta(minutes=1)).isoformat(),
            **provider_state,
        },
    )


def _claimed_run(*, lease_expires_at: datetime, started_at: datetime | None = None) -> ModelRun:
    run = _waiting_run(
        cloud_runner={"job": JOB, "execution": EXECUTION, "starts": 1, "status": "Running"},
        runner={"runner_name": "cloud", "lease_expires_at": lease_expires_at.isoformat()},
    )
    run.phase = "inference"
    run.started_at = started_at
    return run


def _converge(run: ModelRun, now: datetime = NOW) -> bool:
    return model_run_self_hosted._converge(FakeSession(), run, now)  # type: ignore[arg-type]


def _started(jobs: FakeJobs) -> ModelRun:
    run = _waiting_run()
    _converge(run)
    assert jobs.started == [JOB]
    return run


def test_waiting_run_starts_one_execution_and_records_it(
    jobs: FakeJobs, scheduled: list[float]
) -> None:
    run = _waiting_run()

    assert _converge(run) is True

    assert jobs.started == [JOB]
    assert run.provider_state["cloud_runner"] == {
        "job": JOB,
        "execution": EXECUTION,
        "starts": 1,
        "checked_at": NOW.isoformat(),
    }
    assert run.phase == AWAITING_RUNNER
    assert run.progress["message"] == "Starting a cloud GPU runner"
    assert scheduled == [15]


def test_a_retried_step_watches_the_recorded_execution_instead_of_starting_another(
    jobs: FakeJobs, scheduled: list[float]
) -> None:
    run = _started(jobs)

    _converge(run, NOW + STATUS_DUE)
    _converge(run, NOW + 2 * STATUS_DUE)

    assert jobs.started == [JOB]
    assert run.provider_state["cloud_runner"]["status"] == "Running"
    assert run.status == "provisioning"


def test_azure_is_read_once_a_minute_while_the_claim_is_checked_every_poll(
    jobs: FakeJobs, scheduled: list[float]
) -> None:
    run = _started(jobs)

    for seconds in (15, 30, 45):
        _converge(run, NOW + timedelta(seconds=seconds))
    assert jobs.status_reads == 0
    _converge(run, NOW + STATUS_DUE)

    assert jobs.status_reads == 1
    assert scheduled == [15, 15, 15, 15, 15]


def test_a_label_without_a_runner_job_waits_for_a_runner_exactly_as_before(
    jobs: FakeJobs, scheduled: list[float]
) -> None:
    run = _waiting_run(label="gpu-5090")

    assert _converge(run) is False

    assert jobs.started == []
    assert "cloud_runner" not in run.provider_state
    assert scheduled == []


@pytest.mark.parametrize("status", ["Failed", "Stopped"])
def test_an_execution_that_ended_without_claiming_fails_the_run_at_once(
    jobs: FakeJobs, scheduled: list[float], status: str
) -> None:
    run = _started(jobs)
    jobs.status = status

    assert _converge(run, NOW + STATUS_DUE) is True

    assert run.status == "failed"
    assert run.terminal_error_code == "cloud_runner_exited_without_claim"
    assert f"ended ({status})" in run.terminal_error_message
    assert jobs.started == [JOB]
    assert jobs.stopped == []


def test_an_execution_azure_no_longer_knows_fails_the_run(
    jobs: FakeJobs, scheduled: list[float]
) -> None:
    run = _started(jobs)
    jobs.status_error = AzureContainerAppsRequestError("get job execution", 404, "NotFound")

    _converge(run, NOW + STATUS_DUE)

    assert run.terminal_error_code == "cloud_runner_exited_without_claim"
    assert "NotFound" in run.terminal_error_message
    assert jobs.stopped == []


def test_a_clean_exit_that_claimed_another_run_gets_a_bounded_replacement(
    jobs: FakeJobs, scheduled: list[float]
) -> None:
    run = _started(jobs)
    jobs.status = "Succeeded"

    for tick in range(1, model_run_cloud_runner.MAX_EXECUTION_STARTS):
        _converge(run, NOW + tick * STATUS_DUE)
        assert run.status == "provisioning"
    assert len(jobs.started) == model_run_cloud_runner.MAX_EXECUTION_STARTS
    assert run.provider_state["cloud_runner"]["execution"] == f"{JOB}-exec3"

    _converge(run, NOW + 10 * STATUS_DUE)

    assert len(jobs.started) == model_run_cloud_runner.MAX_EXECUTION_STARTS
    assert run.terminal_error_code == "cloud_runner_exited_without_claim"


def test_a_clean_exit_is_not_replaced_once_the_runner_no_longer_applies(
    jobs: FakeJobs, scheduled: list[float]
) -> None:
    run = _started(jobs)
    jobs.status = "Succeeded"
    jobs.configured[LABEL] = None  # type: ignore[attr-defined]

    _converge(run, NOW + STATUS_DUE)

    assert jobs.started == [JOB]
    assert run.terminal_error_code == "cloud_runner_exited_without_claim"


@pytest.mark.parametrize("status_code", [400, 403, 404])
def test_a_refused_start_fails_the_run_with_the_azure_error(
    jobs: FakeJobs, scheduled: list[float], status_code: int
) -> None:
    jobs.start_error = AzureContainerAppsRequestError("start job", status_code, "denied")
    run = _waiting_run()

    _converge(run)

    assert run.status == "failed"
    assert run.terminal_error_code == "cloud_runner_start_failed"
    assert "denied" in run.terminal_error_message
    assert "last_error" not in run.provider_state.get("cloud_runner", {})


def test_missing_azure_settings_fail_the_run_instead_of_waiting(
    jobs: FakeJobs, scheduled: list[float]
) -> None:
    jobs.start_error = AzureContainerAppsConfigurationError("Missing settings: subscription_id")
    run = _waiting_run()

    _converge(run)

    assert run.terminal_error_code == "cloud_runner_start_failed"
    assert "subscription_id" in run.terminal_error_message


@pytest.mark.parametrize(
    ("error", "least_delay"),
    [
        (AzureContainerAppsRequestError("start job", 429, "busy", retry_after_seconds=40), 40),
        (AzureContainerAppsRequestError("start job", 503, "unavailable"), 1),
        (ConnectionError("network down"), 1),
    ],
)
def test_a_transient_start_failure_retries_with_backoff_then_starts_once(
    jobs: FakeJobs, scheduled: list[float], error: Exception, least_delay: int
) -> None:
    jobs.start_error = error
    run = _waiting_run()

    _converge(run)

    assert run.status == "provisioning"
    state = run.provider_state["cloud_runner"]
    assert state["failures"] == 1 and "execution" not in state
    assert str(error) in state["last_error"]
    assert scheduled[-1] >= least_delay

    jobs.start_error = None
    _converge(run, NOW + timedelta(minutes=1))

    assert jobs.started == [JOB]
    assert "failures" not in run.provider_state["cloud_runner"]
    assert "last_error" not in run.provider_state["cloud_runner"]


def test_transient_start_failures_are_bounded(jobs: FakeJobs, scheduled: list[float]) -> None:
    jobs.start_error = AzureContainerAppsRequestError("start job", 500, "boom")
    run = _waiting_run()

    for tick in range(settings.model_azure_reconcile_max_failures):
        _converge(run, NOW + timedelta(minutes=tick))

    assert run.terminal_error_code == "cloud_runner_start_failed"
    assert "after 3 attempts" in run.terminal_error_message


def test_a_transient_status_failure_keeps_waiting_and_records_the_error(
    jobs: FakeJobs, scheduled: list[float]
) -> None:
    run = _started(jobs)
    jobs.status_error = AzureContainerAppsRequestError("get job execution", 502, "gateway")

    _converge(run, NOW + STATUS_DUE)

    assert run.status == "provisioning"
    assert "gateway" in run.provider_state["cloud_runner"]["last_error"]

    jobs.status_error = None
    _converge(run, NOW + 2 * STATUS_DUE)

    assert "last_error" not in run.provider_state["cloud_runner"]
    assert jobs.started == [JOB]


def test_a_refused_status_read_fails_the_run_and_stops_its_execution(
    jobs: FakeJobs, scheduled: list[float]
) -> None:
    run = _started(jobs)
    jobs.status_error = AzureContainerAppsRequestError("get job execution", 403, "forbidden")

    _converge(run, NOW + STATUS_DUE)

    assert run.terminal_error_code == "cloud_runner_status_failed"
    assert jobs.stopped == [(JOB, EXECUTION)]
    assert run.provider_state["cloud_runner"]["stop_reason"] == "cloud_runner_status_failed"


def test_cancelling_a_waiting_run_stops_its_execution(
    jobs: FakeJobs, scheduled: list[float]
) -> None:
    run = _started(jobs)
    run.cancel_requested_at = NOW

    _converge(run, NOW + timedelta(seconds=5))

    assert run.status == "cancelled"
    assert jobs.stopped == [(JOB, EXECUTION)]
    assert run.provider_state["cloud_runner"]["stop_reason"] == "cancelled_before_claim"


def test_the_claim_timeout_stops_the_execution(jobs: FakeJobs, scheduled: list[float]) -> None:
    run = _started(jobs)

    _converge(run, NOW + timedelta(seconds=settings.model_runner_claim_timeout_seconds + 60))

    assert run.terminal_error_code == "runner_unavailable"
    assert jobs.stopped == [(JOB, EXECUTION)]


def test_a_lost_runner_stops_its_execution_and_still_fails_the_run(
    jobs: FakeJobs, scheduled: list[float]
) -> None:
    jobs.stop_error = AzureContainerAppsRequestError("stop job execution", 500, "boom")
    run = _claimed_run(lease_expires_at=NOW - timedelta(seconds=1), started_at=NOW)

    assert _converge(run) is True

    assert run.terminal_error_code == "runner_lost"
    assert jobs.stopped == [(JOB, EXECUTION)]
    state = run.provider_state["cloud_runner"]
    assert state["stop_reason"] == "runner_lost"
    assert "boom" in state["stop_error"]


def test_exceeding_max_runtime_stops_the_execution(jobs: FakeJobs, scheduled: list[float]) -> None:
    started = NOW - timedelta(seconds=3600 + settings.model_runner_runtime_grace_seconds + 1)
    run = _claimed_run(lease_expires_at=NOW + timedelta(seconds=60), started_at=started)

    _converge(run)

    assert run.terminal_error_code == "max_runtime_exceeded"
    assert jobs.stopped == [(JOB, EXECUTION)]


def test_a_claimed_cancel_gives_the_runner_a_lease_period_before_stopping(
    jobs: FakeJobs, scheduled: list[float]
) -> None:
    run = _claimed_run(lease_expires_at=NOW + timedelta(seconds=60), started_at=NOW)
    run.cancel_requested_at = NOW - timedelta(seconds=10)

    assert _converge(run) is False
    assert jobs.stopped == []

    run.cancel_requested_at = NOW - timedelta(seconds=settings.model_runner_lease_seconds + 1)
    _converge(run)
    _converge(run, NOW + timedelta(seconds=5))

    assert jobs.stopped == [(JOB, EXECUTION)]
    assert run.status == "provisioning"


def test_an_execution_already_known_to_have_ended_is_not_stopped(
    jobs: FakeJobs, scheduled: list[float]
) -> None:
    run = _claimed_run(lease_expires_at=NOW - timedelta(seconds=1), started_at=NOW)
    run.provider_state = {
        **run.provider_state,
        "cloud_runner": {**run.provider_state["cloud_runner"], "status": "Failed"},
    }

    _converge(run)

    assert run.terminal_error_code == "runner_lost"
    assert jobs.stopped == []


class _MappingSession:
    """Answers the runner lookup with a fixed runner id, and records whether it was asked."""

    def __init__(self, runner_id: uuid.UUID | None) -> None:
        self.runner_id = runner_id
        self.queries = 0

    def exec(self, _statement: Any) -> Any:
        self.queries += 1
        return SimpleNamespace(first=lambda: self.runner_id)


def test_a_mapped_runner_found_for_the_run_gives_its_job(monkeypatch: pytest.MonkeyPatch) -> None:
    runner_id = uuid.uuid4()
    monkeypatch.setattr(settings, "model_runner_aca_jobs", {str(runner_id): JOB})

    found = _MappingSession(runner_id)
    assert model_run_cloud_runner.configured_job(found, _waiting_run()) == JOB  # type: ignore[arg-type]
    absent = _MappingSession(None)
    assert model_run_cloud_runner.configured_job(absent, _waiting_run()) is None  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("mapping", "label"),
    [({}, LABEL), ({str(uuid.uuid4()): JOB}, None), ({str(uuid.uuid4()): JOB}, 7)],
)
def test_no_mapping_or_no_label_never_queries_runners(
    monkeypatch: pytest.MonkeyPatch, mapping: dict[str, str], label: Any
) -> None:
    monkeypatch.setattr(settings, "model_runner_aca_jobs", mapping)
    session = _MappingSession(uuid.uuid4())

    assert model_run_cloud_runner.configured_job(session, _waiting_run(label=label)) is None  # type: ignore[arg-type]
    assert session.queries == 0


def test_the_jobs_client_uses_the_configured_azure_scope(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, str, str]] = []
    monkeypatch.setattr(settings, "model_azure_subscription_id", "sub-1")
    monkeypatch.setattr(settings, "model_azure_resource_group", "rg-1")
    monkeypatch.setattr(settings, "model_serving_azure_api_version", "2025-07-01")
    monkeypatch.setattr(
        model_run_cloud_runner, "shared_jobs_client", lambda *scope: calls.append(scope) or "client"
    )

    assert model_run_cloud_runner.jobs_client() == "client"
    assert calls == [("sub-1", "rg-1", "2025-07-01")]


def test_a_recorded_execution_without_a_check_time_is_read_at_once(
    jobs: FakeJobs, scheduled: list[float]
) -> None:
    run = _waiting_run(cloud_runner={"job": JOB, "execution": EXECUTION, "starts": 1})

    _converge(run)

    assert jobs.status_reads == 1
    assert run.provider_state["cloud_runner"]["checked_at"] == NOW.isoformat()


@pytest.mark.parametrize("ending", ["cancel", "claim_timeout"])
def test_a_run_ended_before_its_claim_never_starts_a_cloud_runner(
    jobs: FakeJobs, scheduled: list[float], monkeypatch: pytest.MonkeyPatch, ending: str
) -> None:
    def must_not_run(*_args: Any) -> None:
        raise AssertionError("a finished run reached the cloud runner step")

    monkeypatch.setattr(model_run_self_hosted, "cloud_runner_step", must_not_run)
    run = _waiting_run()
    now = NOW
    if ending == "cancel":
        run.cancel_requested_at = NOW
    else:
        now = NOW + timedelta(seconds=settings.model_runner_claim_timeout_seconds + 60)

    assert _converge(run, now) is True

    assert run.status == ("cancelled" if ending == "cancel" else "failed")
    assert jobs.started == []
