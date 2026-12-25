"""A scheduled run whose process died is closed out instead of staying ``running``.

``run_task`` records the outcome after the handler returns, so a deploy
restart that SIGKILLs the scheduler mid-``pg_dump`` left ``backup_daily`` at
``running`` with no end, no failure alert, and an admin page claiming a dump
in progress hours after it died. ``reconcile_interrupted_runs`` runs at the
start of every scheduler tick against real rows.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import delete
from sqlalchemy.engine import Engine
from sqlmodel import Session

import backend.core.ops.scheduled_tasks as task_ops
from backend.core.ops.scheduled_tasks import (
    DEFAULT_RUNNING_TIMEOUT,
    PeriodicTask,
    reconcile_interrupted_runs,
)
from backend.core.ops.scheduled_tasks import runtime as runtime_module
from backend.models.operations.scheduled_task_states import ScheduledTaskState
from backend.workers import scheduler

NOW = datetime(2026, 10, 10, 5, 0, 0, tzinfo=timezone.utc)
BACKUP_WINDOW = timedelta(minutes=75)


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


def _task(names: list[str], running_timeout: timedelta | None = None) -> PeriodicTask:
    name = f"interrupt_test_{uuid.uuid4().hex[:12]}"
    names.append(name)
    return PeriodicTask(
        name=name,
        description="interrupted run test",
        cron="0 3 * * *",
        handler=lambda _s: None,
        running_timeout=running_timeout,
    )


def _seed(
    engine: Engine,
    name: str,
    status: str,
    last_progress: datetime,
    next_run_at: datetime = NOW + timedelta(hours=22),
) -> None:
    with Session(engine) as s:
        s.add(
            ScheduledTaskState(
                task_name=name,
                last_status=status,
                last_run_at=last_progress,
                progress_phase=status,
                progress_message="Worker started this task.",
                progress_updated_at=last_progress,
                next_run_at=next_run_at,
            )
        )
        s.commit()


def _state(engine: Engine, name: str) -> ScheduledTaskState:
    with Session(engine) as s:
        row = s.get(ScheduledTaskState, name)
        assert row is not None
        s.expunge(row)
        return row


def test_dead_backup_past_its_window_is_failed_and_alerted(
    engine: Engine, task_names: list[str], alerts: list[tuple[str, str | None]]
) -> None:
    backup = _task(task_names, running_timeout=BACKUP_WINDOW)
    _seed(engine, backup.name, "running", NOW - BACKUP_WINDOW - timedelta(seconds=1))

    with Session(engine) as session:
        reconciled = reconcile_interrupted_runs(session, [backup], now=NOW)

    assert backup.name in reconciled
    row = _state(engine, backup.name)
    assert row.last_status == "failure"
    assert row.progress_phase == "failed"
    assert row.last_error is not None and "Interrupted" in row.last_error
    assert "75-minute running window" in row.last_error
    # Nothing re-runs: the slot was claimed when the run started.
    assert row.next_run_at is not None
    assert row.next_run_at.replace(tzinfo=timezone.utc) == NOW + timedelta(hours=22)
    assert [name for name, _ in alerts] == [backup.name]


def test_live_backup_inside_its_window_is_left_running(
    engine: Engine, task_names: list[str], alerts: list[tuple[str, str | None]]
) -> None:
    # 40 minutes into a dump: past the 30-minute default, inside its own window.
    backup = _task(task_names, running_timeout=BACKUP_WINDOW)
    _seed(engine, backup.name, "running", NOW - timedelta(minutes=40))

    with Session(engine) as session:
        reconciled = reconcile_interrupted_runs(session, [backup], now=NOW)

    assert backup.name not in reconciled
    assert _state(engine, backup.name).last_status == "running"
    assert alerts == []


def test_default_window_applies_to_tasks_without_their_own(
    engine: Engine, task_names: list[str], alerts: list[tuple[str, str | None]]
) -> None:
    fresh = _task(task_names)
    stale = _task(task_names)
    _seed(engine, fresh.name, "running", NOW - DEFAULT_RUNNING_TIMEOUT + timedelta(minutes=1))
    _seed(engine, stale.name, "running", NOW - DEFAULT_RUNNING_TIMEOUT)

    with Session(engine) as session:
        reconcile_interrupted_runs(session, [fresh, stale], now=NOW)

    assert _state(engine, fresh.name).last_status == "running"
    assert _state(engine, stale.name).last_status == "failure"


def test_dead_run_with_a_pending_cancel_is_cancelled_without_an_alert(
    engine: Engine, task_names: list[str], alerts: list[tuple[str, str | None]]
) -> None:
    task = _task(task_names)
    _seed(engine, task.name, "cancelling", NOW - timedelta(hours=2))

    with Session(engine) as session:
        reconcile_interrupted_runs(session, [task], now=NOW)

    row = _state(engine, task.name)
    assert row.last_status == "cancelled"
    assert row.last_error is None
    assert alerts == []


def test_scheduler_tick_reconciles_before_running_due_tasks(
    engine: Engine,
    task_names: list[str],
    alerts: list[tuple[str, str | None]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dead = _task(task_names, running_timeout=BACKUP_WINDOW)
    now = datetime.now(timezone.utc)
    _seed(engine, dead.name, "running", now - timedelta(days=1), now + timedelta(hours=22))
    monkeypatch.setattr(task_ops, "get_registry", lambda: [dead])
    monkeypatch.setattr(scheduler.settings, "scheduled_tasks_enabled", True)

    with Session(engine) as session:
        run_count = scheduler._tick_scheduled_tasks(session)

    # Not due (next_run_at is in the future), but no longer wedged at running.
    assert run_count == 0
    assert _state(engine, dead.name).last_status == "failure"
    assert [name for name, _ in alerts] == [dead.name]
