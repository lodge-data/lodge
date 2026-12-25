"""Runner presence does not reserve a job while its host GPU is busy."""

from __future__ import annotations

import pytest

from backend.models.modeling.lifecycle import ModelRun
from backend.tests.api.modeling.test_model_runner_protocol import harness as harness
from backend.tests.support.model_runner_fixtures import RUNNER_LABEL, RunnerHarness

pytestmark = pytest.mark.integration


def test_busy_runner_keeps_work_queued_and_can_claim_when_available(harness: RunnerHarness):
    run_id = harness.admit()
    harness.step()
    response = harness.call(
        "POST",
        "/claim",
        json={
            "labels": [RUNNER_LABEL],
            "runner_version": "1.2.0",
            "available": False,
        },
    )
    assert response.status_code == 204
    harness.session.expire_all()
    run = harness.session.get(ModelRun, run_id)
    assert (run.status, run.phase) == ("provisioning", "awaiting_runner")
    assert run.provider_job_id is None
    harness.session.refresh(harness.runner)
    assert harness.runner.last_seen_version == "1.2.0"
    assert harness.runner.last_seen_at is not None
    claimed = harness.claim()
    assert claimed.status_code == 200
    assert claimed.json()["run_id"] == str(run_id)


def test_runner_availability_is_a_strict_boolean(harness: RunnerHarness):
    response = harness.call(
        "POST",
        "/claim",
        json={
            "labels": [RUNNER_LABEL],
            "runner_version": "1.2.0",
            "available": "false",
        },
    )
    assert response.status_code == 422
