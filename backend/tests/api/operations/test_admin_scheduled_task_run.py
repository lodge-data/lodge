"""A manual run carries its claim, so a redelivered message cannot run it twice.

The admin "run now" button queues a worker message. Dramatiq redelivers a
message whose worker died before acking it (a deploy restart mid-dump), so the
message names the ``queued`` claim it serves and the worker runs that claim
at most once.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

import backend.core.ops.scheduled_tasks as task_ops
from backend.core.ops.scheduled_tasks import PeriodicTask, claim_token
from backend.models.operations.scheduled_task_states import ScheduledTaskState
from backend.workers.schedules import tasks as schedule_actors

pytestmark = pytest.mark.integration


@pytest.fixture
def manual_task(monkeypatch: pytest.MonkeyPatch) -> tuple[PeriodicTask, list[str]]:
    runs: list[str] = []
    task = PeriodicTask(
        name=f"manual_claim_test_{uuid.uuid4().hex[:12]}",
        description="manual claim test",
        cron="0 3 * * *",
        handler=lambda _session: runs.append("ran"),
    )
    monkeypatch.setattr(task_ops, "get_registry", lambda: [task])
    return task, runs


def test_manual_run_message_carries_the_claim_and_runs_once(
    admin_client: TestClient,
    db_session: Session,
    manual_task: tuple[PeriodicTask, list[str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task, runs = manual_task
    sent: list[dict[str, object]] = []
    monkeypatch.setattr(
        schedule_actors.run_manual_scheduled_task,
        "send_with_options",
        lambda **options: sent.append(options),
    )

    res = admin_client.post(f"/api/admin/scheduled-tasks/{task.name}/run")

    assert res.status_code == 200, res.text
    state = db_session.get(ScheduledTaskState, task.name)
    assert state is not None and state.last_status == "queued"
    token = claim_token(state)
    assert sent == [{"args": (task.name, token), "time_limit": 30 * 60 * 1000}]

    # The worker sees the API's rows through the test's isolated connection.
    monkeypatch.setattr(
        schedule_actors._runtime,
        "get_session",
        lambda: Session(bind=db_session.connection(), join_transaction_mode="create_savepoint"),
    )
    # The second call is Dramatiq redelivering the message.
    schedule_actors.run_manual_scheduled_task.fn(task.name, token)
    schedule_actors.run_manual_scheduled_task.fn(task.name, token)

    assert runs == ["ran"]
    db_session.expire_all()
    state = db_session.get(ScheduledTaskState, task.name)
    assert state is not None and state.last_status == "success"


def test_manual_run_is_refused_while_a_run_is_in_flight(
    admin_client: TestClient,
    db_session: Session,
    manual_task: tuple[PeriodicTask, list[str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task, _runs = manual_task
    sent: list[dict[str, object]] = []
    monkeypatch.setattr(
        schedule_actors.run_manual_scheduled_task,
        "send_with_options",
        lambda **options: sent.append(options),
    )
    started = datetime.now(timezone.utc) - timedelta(minutes=10)
    db_session.add(
        ScheduledTaskState(task_name=task.name, last_status="running", last_run_at=started)
    )
    db_session.commit()

    res = admin_client.post(f"/api/admin/scheduled-tasks/{task.name}/run")

    assert res.status_code == 409, res.text
    assert "already running" in res.json()["detail"]
    assert sent == []
    db_session.expire_all()
    state = db_session.get(ScheduledTaskState, task.name)
    assert state is not None and state.last_status == "running"


def test_manual_run_that_cannot_be_sent_is_recorded_failed_not_left_queued(
    admin_client: TestClient,
    db_session: Session,
    manual_task: tuple[PeriodicTask, list[str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task, _runs = manual_task

    def _broker_down(**_options: object) -> None:
        raise ConnectionError("redis unreachable")

    monkeypatch.setattr(
        schedule_actors.run_manual_scheduled_task, "send_with_options", _broker_down
    )
    monkeypatch.setattr(task_ops.runtime, "_fire_task_failure_alert", lambda *_args: None)

    res = admin_client.post(f"/api/admin/scheduled-tasks/{task.name}/run")

    assert res.status_code == 500
    db_session.expire_all()
    state = db_session.get(ScheduledTaskState, task.name)
    assert state is not None and state.last_status == "failure"
    assert state.last_error is not None and "redis unreachable" in state.last_error
