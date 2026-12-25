"""A run on a label of a runner mapped to a Container Apps Job starts one cloud runner.

The run is admitted through the API and driven by the real lifecycle actors;
only the Azure Container Apps Jobs client is replaced. A Job applies only to an
enabled mapped runner of the run's own tenant that has the run's label.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.config import settings
from backend.models.access.users import User
from backend.models.modeling.lifecycle import ModelRun
from backend.models.projects.projects import Project
from backend.models.tenants.tenants import Tenant
from backend.modules.modeling.runner_registry import disable_runner, register_runner
from backend.tests.support.model_runner_fixtures import (
    RUNNER_LABEL,
    FakeJobs,
    RunnerHarness,
    video_world,
)

pytestmark = pytest.mark.integration

JOB = "lodge-model-runner-gpu"


@pytest.fixture
def harness(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> RunnerHarness:
    world = video_world(admin_client, db_session, project, admin_user)
    return RunnerHarness(admin_client, db_session, monkeypatch, world)


def _map(monkeypatch: pytest.MonkeyPatch, runner_id: uuid.UUID) -> None:
    monkeypatch.setattr(settings, "model_runner_aca_jobs", {str(runner_id): JOB})


@pytest.fixture
def jobs(fake_jobs: FakeJobs, harness: RunnerHarness, monkeypatch: pytest.MonkeyPatch) -> FakeJobs:
    _map(monkeypatch, harness.runner.id)
    return fake_jobs


def _run(session: Session, run_id: uuid.UUID) -> ModelRun:
    session.expire_all()
    run = session.get(ModelRun, run_id)
    assert run is not None
    return run


def _expire_status_interval(harness: RunnerHarness, run_id: uuid.UUID) -> None:
    run = _run(harness.session, run_id)
    state = dict(run.provider_state["cloud_runner"])
    state.pop("checked_at")
    run.provider_state = {**run.provider_state, "cloud_runner": state}
    harness.session.add(run)
    harness.session.commit()


def _assert_waits_for_a_machine(harness: RunnerHarness, fake_jobs: FakeJobs) -> None:
    run_id = harness.admit()
    harness.step()
    assert harness.messages[0][3] > 0  # the next check is the claim timeout, as before
    harness.step()

    run = _run(harness.session, run_id)
    assert fake_jobs.started == []
    assert "cloud_runner" not in run.provider_state
    assert run.phase == "awaiting_runner"


def test_a_waiting_run_starts_one_cloud_runner_that_then_claims_it(
    harness: RunnerHarness, jobs: FakeJobs
) -> None:
    run_id = harness.admit()
    harness.step()  # stage inputs; the cloud runner starts in the next step
    assert jobs.started == []
    assert harness.messages[0][3] == 0

    harness.step()
    run = _run(harness.session, run_id)
    assert jobs.started == [JOB]
    assert run.phase == "awaiting_runner"
    assert run.provider_state["cloud_runner"]["execution"] == f"{JOB}-exec1"

    harness.step()  # a later check watches the same execution
    assert jobs.started == [JOB]

    claimed = harness.claim()
    assert claimed.status_code == 200, claimed.text
    assert claimed.json()["run_id"] == str(run_id)


def test_a_cloud_runner_that_exits_without_claiming_fails_the_run(
    harness: RunnerHarness, jobs: FakeJobs
) -> None:
    run_id = harness.admit()
    harness.step()
    harness.step()
    jobs.status = "Failed"
    _expire_status_interval(harness, run_id)

    harness.step()

    run = _run(harness.session, run_id)
    assert run.status == "failed"
    assert run.terminal_error_code == "cloud_runner_exited_without_claim"
    assert harness.claim().status_code == 204


def test_cancelling_before_the_claim_stops_the_cloud_runner(
    harness: RunnerHarness, jobs: FakeJobs
) -> None:
    run_id = harness.admit()
    harness.step()
    harness.step()

    response = harness.client.post(f"/api/model-runs/{run_id}/cancel")
    assert response.status_code in {200, 202}, response.text
    harness.settle()

    run = _run(harness.session, run_id)
    assert run.status == "cancelled"
    assert jobs.stopped == [(JOB, f"{JOB}-exec1")]


def test_a_runner_of_another_tenant_never_starts_a_cloud_runner(
    harness: RunnerHarness, fake_jobs: FakeJobs, monkeypatch: pytest.MonkeyPatch
) -> None:
    suffix = uuid.uuid4().hex[:8]
    other_tenant = Tenant(name="Other tenant", slug=f"other-{suffix}")
    harness.session.add(other_tenant)
    harness.session.flush()
    other, _token = register_runner(
        harness.session,
        tenant_id=other_tenant.id,
        name=f"other-{suffix}",
        labels=[RUNNER_LABEL],
        actor_id=harness.runner.created_by,
    )
    harness.session.commit()
    _map(monkeypatch, other.id)

    _assert_waits_for_a_machine(harness, fake_jobs)


def test_a_disabled_runner_never_starts_a_cloud_runner(
    harness: RunnerHarness, fake_jobs: FakeJobs, monkeypatch: pytest.MonkeyPatch
) -> None:
    disable_runner(harness.runner)
    harness.session.add(harness.runner)
    harness.session.commit()
    _map(monkeypatch, harness.runner.id)

    _assert_waits_for_a_machine(harness, fake_jobs)


def test_a_mapped_runner_without_the_run_label_never_starts_a_cloud_runner(
    harness: RunnerHarness, fake_jobs: FakeJobs, monkeypatch: pytest.MonkeyPatch
) -> None:
    other, _token = register_runner(
        harness.session,
        tenant_id=harness.runner.tenant_id,
        name=f"cpu-{uuid.uuid4().hex[:6]}",
        labels=["cuda11"],
        actor_id=harness.runner.created_by,
    )
    harness.session.commit()
    _map(monkeypatch, other.id)

    _assert_waits_for_a_machine(harness, fake_jobs)
