"""What the self-hosted lifecycle lane converges that a runner cannot.

A lapsed lease fails the run as ``runner_lost`` without handing it to another
runner; cancellation ends an unclaimed run at once and reaches a running one
through its heartbeat; a run nobody claims, or one that overruns its runtime,
fails with a stated reason; and the host's cost is declared, never queried.
"""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.base import utcnow
from backend.models.modeling.lifecycle import ModelRun
from backend.models.projects.projects import Project
from backend.modules.modeling.runner_leases import runner_state, set_runner_state
from backend.tests.support.model_runner_fixtures import RunnerHarness, video_world

pytestmark = pytest.mark.integration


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


def _run(session: Session, run_id: uuid.UUID) -> ModelRun:
    session.expire_all()
    run = session.get(ModelRun, run_id)
    assert run is not None
    return run


def _poll(harness: RunnerHarness, run_id: uuid.UUID) -> None:
    """Dispatch the run's lifecycle check now, as the recovery sweep would."""

    run = _run(harness.session, run_id)
    run.lifecycle_next_at = utcnow() - timedelta(seconds=1)
    run.lifecycle_claim_token = None
    harness.session.add(run)
    harness.session.commit()
    harness.messages.clear()
    assert harness._dispatch(run_id)
    harness.step()


def _claimed(harness: RunnerHarness) -> tuple[uuid.UUID, str]:
    run_id = harness.admit()
    harness.step()
    claim = harness.claim()
    assert claim.status_code == 200, claim.text
    return run_id, claim.json()["lease_token"]


def test_a_lapsed_lease_fails_the_run_as_runner_lost(harness: RunnerHarness) -> None:
    run_id, lease = _claimed(harness)
    assert harness.heartbeat(run_id, lease, percent=10).status_code == 200
    run = _run(harness.session, run_id)
    state = runner_state(run)
    state["lease_expires_at"] = (utcnow() - timedelta(seconds=5)).isoformat()
    set_runner_state(run, state)
    run.started_at = utcnow() - timedelta(hours=1)
    harness.session.add(run)
    harness.session.commit()

    _poll(harness, run_id)

    lost = _run(harness.session, run_id)
    assert lost.status == "failed"
    assert lost.terminal_error_code == "runner_lost"
    assert "was not handed to another runner" in (lost.terminal_error_message or "")
    assert lost.cost_reconciliation_status == "reconciled"
    assert lost.actual_cost_microusd == 900_000  # one declared hour
    assert harness.claim().status_code == 204
    assert harness.heartbeat(run_id, lease).json()["detail"]["code"] == "run_finished"


def test_cancel_before_any_claim_ends_the_run_at_once(harness: RunnerHarness) -> None:
    run_id = harness.admit()
    harness.step()

    response = harness.client.post(f"/api/model-runs/{run_id}/cancel")
    assert response.status_code == 202, response.text
    harness.settle()

    cancelled = _run(harness.session, run_id)
    assert cancelled.status == "cancelled"
    assert cancelled.cost_reconciliation_status == "not_incurred"
    assert cancelled.actual_cost_microusd == 0
    assert harness.claim().status_code == 204


def test_cancel_reaches_a_running_runner_through_its_heartbeat(harness: RunnerHarness) -> None:
    run_id, lease = _claimed(harness)
    assert harness.heartbeat(run_id, lease).json()["cancel_requested"] is False

    assert harness.client.post(f"/api/model-runs/{run_id}/cancel").status_code == 202
    beat = harness.heartbeat(run_id, lease)
    assert beat.status_code == 200
    assert beat.json()["cancel_requested"] is True
    assert _run(harness.session, run_id).status == "cancelling"
    stopped = harness.complete(run_id, lease, status="cancelled", error_message="Stopped by user")
    assert stopped.status_code == 200, stopped.text
    harness.settle()

    cancelled = _run(harness.session, run_id)
    assert cancelled.status == "cancelled"
    assert cancelled.cost_reconciliation_status == "reconciled"


def test_a_reported_failure_ends_the_run_with_its_message(harness: RunnerHarness) -> None:
    run_id, lease = _claimed(harness)
    harness.heartbeat(run_id, lease)

    response = harness.complete(
        run_id, lease, status="failed", error_message="CUDA out of memory at frame 812"
    )
    assert response.status_code == 200
    conflicting = harness.complete(run_id, lease, status="cancelled")
    assert conflicting.status_code == 409
    assert conflicting.json()["detail"]["code"] == "already_completed"
    harness.settle()

    failed = _run(harness.session, run_id)
    assert failed.status == "failed"
    assert failed.terminal_error_code == "runner_failed"
    assert failed.terminal_error_message == "CUDA out of memory at frame 812"


def test_an_unclaimed_run_fails_after_the_claim_timeout(
    harness: RunnerHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_id = harness.admit()
    harness.step()
    _poll(harness, run_id)
    assert _run(harness.session, run_id).phase == "awaiting_runner"

    monkeypatch.setattr("backend.config.settings.model_runner_claim_timeout_seconds", 0)
    _poll(harness, run_id)

    failed = _run(harness.session, run_id)
    assert failed.status == "failed"
    assert failed.terminal_error_code == "runner_unavailable"
    assert "gpu-5090" in (failed.terminal_error_message or "")
    assert failed.cost_reconciliation_status == "not_incurred"


def test_a_run_past_its_runtime_and_grace_fails(harness: RunnerHarness) -> None:
    run_id, lease = _claimed(harness)
    harness.heartbeat(run_id, lease)
    run = _run(harness.session, run_id)
    run.started_at = utcnow() - timedelta(seconds=run.max_runtime_seconds + 301)
    harness.session.add(run)
    harness.session.commit()

    _poll(harness, run_id)

    failed = _run(harness.session, run_id)
    assert failed.terminal_error_code == "max_runtime_exceeded"
    assert harness.heartbeat(run_id, lease).status_code == 409


def test_a_healthy_running_run_keeps_polling_and_accrues_cost(harness: RunnerHarness) -> None:
    run_id, lease = _claimed(harness)
    harness.heartbeat(run_id, lease)
    run = _run(harness.session, run_id)
    run.started_at = utcnow() - timedelta(minutes=30)
    harness.session.add(run)
    harness.session.commit()

    _poll(harness, run_id)

    running = _run(harness.session, run_id)
    assert running.status == "running"
    assert running.accrued_cost_microusd == 450_000
    assert harness.messages
    assert 85 <= harness.messages[-1][3] <= 90


def test_a_submission_interrupted_while_staging_is_staged_again(harness: RunnerHarness) -> None:
    run_id = harness.admit()
    run = _run(harness.session, run_id)
    run.status = "provisioning"
    run.phase = "staging_inputs"
    harness.session.add(run)
    harness.session.commit()

    _poll(harness, run_id)
    assert _run(harness.session, run_id).status == "queued"
    harness.step()

    assert _run(harness.session, run_id).phase == "awaiting_runner"


def test_an_unclaimed_run_sleeps_until_its_claim_deadline(harness: RunnerHarness) -> None:
    from backend.config import settings

    run_id = harness.admit()
    harness.step()
    assert harness.messages[-1][3] == settings.model_runner_claim_timeout_seconds
    _poll(harness, run_id)
    assert harness.messages[-1][3] > settings.model_runner_poll_interval_seconds


def test_claim_wakes_the_lane_to_watch_the_new_lease(harness: RunnerHarness) -> None:
    run_id, _lease = _claimed(harness)
    harness.settle()
    run = _run(harness.session, run_id)
    assert run.status == "provisioning"
    assert 85 <= harness.messages[-1][3] <= 90


def test_inputs_that_vanished_fail_staging(harness: RunnerHarness) -> None:
    run_id = harness.admit()
    run = _run(harness.session, run_id)
    bindings = [dict(binding) for binding in run.input_bindings]
    bindings[0]["storage_reference"] = "files/gone"
    run.input_bindings = bindings
    harness.session.add(run)
    harness.session.commit()

    harness.step()

    failed = _run(harness.session, run_id)
    assert failed.status == "failed"
    assert failed.terminal_error_code == "input_staging_failed"
    assert failed.cost_reconciliation_status == "not_incurred"


def test_a_runner_late_on_its_lease_may_still_finish_until_the_lane_fails_it(
    harness: RunnerHarness,
) -> None:
    run_id, lease = _claimed(harness)
    harness.heartbeat(run_id, lease)
    run = _run(harness.session, run_id)
    state = runner_state(run)
    state["lease_expires_at"] = (utcnow() - timedelta(seconds=5)).isoformat()
    set_runner_state(run, state)
    harness.session.add(run)
    harness.session.commit()

    assert harness.heartbeat(run_id, lease).status_code == 200
    response = harness.complete(run_id, lease, status="failed", error_message="decoder crashed")
    assert response.status_code == 200, response.text
    harness.settle()

    assert _run(harness.session, run_id).terminal_error_code == "runner_failed"
