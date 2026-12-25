"""A ``runs_on_worker`` task is claimed by the tick and run by a worker, once.

On 2026-10-19 ``backup_daily`` ran ``pg_dump`` inside the scheduler tick for
84 minutes, and nothing else ticked: pipeline runs, connector syncs, and
operational rules all stopped, every night, for every tenant. The tick now
only claims the slot and enqueues it. These tests pin the guarantees that
move must keep, against real rows: the tick never runs the handler, a slot is
claimed once, a redelivered message (its worker died mid-dump) never runs a
second dump, and a claim nobody serves is closed instead of staying queued.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import delete
from sqlalchemy.engine import Engine
from sqlmodel import Session

import backend.core.ops.scheduled_tasks as task_ops
from backend.core.ops.scheduled_tasks import (
    PeriodicTask,
    claim_for_worker,
    claim_token,
    ensure_aware,
    reconcile_interrupted_runs,
    run_claimed_task,
)
from backend.core.ops.scheduled_tasks import runtime as runtime_module
from backend.models.operations.scheduled_task_states import ScheduledTaskState
from backend.workers import scheduler
from backend.workers.schedules import tasks as schedule_actors

WINDOW = timedelta(hours=3, minutes=15)


@pytest.fixture
def task_names(engine: Engine) -> Iterator[list[str]]:
    names: list[str] = []
    yield names
    with Session(engine) as s:
        s.execute(delete(ScheduledTaskState).where(ScheduledTaskState.task_name.in_(names)))
        s.commit()


@pytest.fixture
def alerts(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str | None]]:
    sent: list[tuple[str, str | None]] = []
    monkeypatch.setattr(
        runtime_module,
        "_fire_task_failure_alert",
        lambda _session, name, error: sent.append((name, error)),
    )
    return sent


@pytest.fixture
def sent_messages(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, object]]:
    """Capture worker messages instead of sending them to a broker."""
    sent: list[dict[str, object]] = []
    monkeypatch.setattr(
        schedule_actors.run_scheduled_task_on_worker,
        "send_with_options",
        lambda **options: sent.append(options),
    )
    return sent


class _Handler:
    def __init__(self) -> None:
        self.calls = 0

    def __call__(self, _session: Session) -> None:
        self.calls += 1


def _task(names: list[str], handler: _Handler) -> PeriodicTask:
    name = f"worker_dispatch_test_{uuid.uuid4().hex[:12]}"
    names.append(name)
    return PeriodicTask(
        name=name,
        description="worker dispatch test",
        cron="0 3 * * *",
        handler=handler,
        running_timeout=WINDOW,
        runs_on_worker=True,
    )


def _state(engine: Engine, name: str) -> ScheduledTaskState:
    with Session(engine) as s:
        row = s.get(ScheduledTaskState, name)
        assert row is not None
        s.expunge(row)
        return row


def _claim(engine: Engine, task: PeriodicTask, now: datetime | None = None) -> str:
    with Session(engine) as session:
        claimed = claim_for_worker(session, task, now=now)
        assert claimed is not None
        return claim_token(claimed)


def _tick(engine: Engine, monkeypatch: pytest.MonkeyPatch, registry: list[PeriodicTask]) -> int:
    monkeypatch.setattr(task_ops, "get_registry", lambda: registry)
    monkeypatch.setattr(scheduler.settings, "scheduled_tasks_enabled", True)
    with Session(engine) as session:
        return scheduler._tick_scheduled_tasks(session)


def test_tick_claims_and_enqueues_without_running_the_handler(
    engine: Engine,
    task_names: list[str],
    sent_messages: list[dict[str, object]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    handler = _Handler()
    task = _task(task_names, handler)

    assert _tick(engine, monkeypatch, [task]) == 1

    assert handler.calls == 0
    row = _state(engine, task.name)
    assert row.last_status == "queued"
    assert row.progress_phase == "queued"
    # The slot is claimed now: the next tick must not see the task as due.
    assert ensure_aware(row.next_run_at) > datetime.now(timezone.utc)
    assert sent_messages == [
        {
            "args": (task.name, claim_token(row)),
            "time_limit": int(WINDOW.total_seconds() * 1000),
        }
    ]

    assert _tick(engine, monkeypatch, [task]) == 0
    assert len(sent_messages) == 1


def test_worker_runs_the_claim_once_and_a_redelivery_does_nothing(
    engine: Engine,
    task_names: list[str],
    sent_messages: list[dict[str, object]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    handler = _Handler()
    task = _task(task_names, handler)
    _tick(engine, monkeypatch, [task])
    (message,) = sent_messages
    monkeypatch.setattr(schedule_actors._runtime, "get_session", lambda: Session(engine))

    schedule_actors.run_scheduled_task_on_worker.fn(*message["args"])
    assert handler.calls == 1
    finished = _state(engine, task.name)
    assert finished.last_status == "success"
    assert finished.last_duration_ms is not None

    # Dramatiq redelivers a message whose worker died before acking it.
    schedule_actors.run_scheduled_task_on_worker.fn(*message["args"])
    assert handler.calls == 1
    assert _state(engine, task.name).last_status == "success"


def test_redelivery_while_the_first_run_is_still_running_does_not_start_a_second(
    engine: Engine, task_names: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    second = _Handler()
    task = _task(task_names, second)
    token = _claim(engine, task)

    def _first_delivery(session: Session) -> None:
        # The second delivery arrives while the first is mid-dump.
        with Session(engine) as other:
            assert run_claimed_task(other, task, token) is None

    with Session(engine) as session:
        result = run_claimed_task(
            session,
            replace(task, handler=_first_delivery),
            token,
        )
    assert result is not None and result.last_status == "success"
    assert second.calls == 0


def test_message_for_an_older_claim_is_stale(
    engine: Engine, task_names: list[str], alerts: list[tuple[str, str | None]]
) -> None:
    handler = _Handler()
    task = _task(task_names, handler)
    now = datetime.now(timezone.utc)
    old_token = _claim(engine, task, now=now - timedelta(days=1))
    # The old claim was reconciled, then tonight's slot was claimed.
    with Session(engine) as session:
        reconcile_interrupted_runs(session, [task], now=now)
    _claim(engine, task, now=now)

    with Session(engine) as session:
        assert run_claimed_task(session, task, old_token) is None
    assert handler.calls == 0
    assert _state(engine, task.name).last_status == "queued"


def test_due_while_a_run_is_in_flight_skips_the_occurrence(
    engine: Engine,
    task_names: list[str],
    sent_messages: list[dict[str, object]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task = _task(task_names, _Handler())
    now = datetime.now(timezone.utc)
    started = now - timedelta(minutes=40)
    with Session(engine) as s:
        s.add(
            ScheduledTaskState(
                task_name=task.name,
                last_status="running",
                last_run_at=started,
                progress_phase="running",
                progress_updated_at=started,
                next_run_at=now - timedelta(minutes=1),
            )
        )
        s.commit()

    assert _tick(engine, monkeypatch, [task]) == 0

    assert sent_messages == []
    row = _state(engine, task.name)
    assert row.last_status == "running"
    assert ensure_aware(row.last_run_at) == started
    assert ensure_aware(row.next_run_at) > now


def test_send_failure_is_recorded_and_alerted(
    engine: Engine,
    task_names: list[str],
    alerts: list[tuple[str, str | None]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _broker_down(**_options: object) -> None:
        raise ConnectionError("redis unreachable")

    monkeypatch.setattr(
        schedule_actors.run_scheduled_task_on_worker, "send_with_options", _broker_down
    )
    task = _task(task_names, _Handler())

    assert _tick(engine, monkeypatch, [task]) == 0

    row = _state(engine, task.name)
    assert row.last_status == "failure"
    assert row.last_error is not None and "redis unreachable" in row.last_error
    assert ensure_aware(row.next_run_at) > datetime.now(timezone.utc)
    assert [name for name, _ in alerts] == [task.name]


def test_claim_no_worker_served_is_failed_then_its_late_message_is_stale(
    engine: Engine, task_names: list[str], alerts: list[tuple[str, str | None]]
) -> None:
    handler = _Handler()
    task = _task(task_names, handler)
    now = datetime.now(timezone.utc)
    token = _claim(engine, task, now=now - WINDOW - timedelta(seconds=1))

    with Session(engine) as session:
        assert reconcile_interrupted_runs(session, [task], now=now) == [task.name]

    row = _state(engine, task.name)
    assert row.last_status == "failure"
    assert row.last_error is not None and "No worker started it" in row.last_error
    assert [name for name, _ in alerts] == [task.name]

    with Session(engine) as session:
        assert run_claimed_task(session, task, token) is None
    assert handler.calls == 0


def test_run_killed_mid_dump_is_closed_after_its_window_not_left_running(
    engine: Engine, task_names: list[str], alerts: list[tuple[str, str | None]]
) -> None:
    task = _task(task_names, _Handler())
    token = _claim(engine, task)

    class _Killed(BaseException):
        """Stands in for a SIGKILL or dramatiq's time-limit interrupt."""

    def _dies(_session: Session) -> None:
        raise _Killed

    with Session(engine) as session, pytest.raises(_Killed):
        run_claimed_task(
            session,
            replace(task, handler=_dies),
            token,
        )
    assert _state(engine, task.name).last_status == "running"

    later = datetime.now(timezone.utc) + WINDOW + timedelta(minutes=1)
    with Session(engine) as session:
        assert reconcile_interrupted_runs(session, [task], now=later) == [task.name]
    row = _state(engine, task.name)
    assert row.last_status == "failure"
    assert row.last_error is not None and "process running it stopped" in row.last_error
