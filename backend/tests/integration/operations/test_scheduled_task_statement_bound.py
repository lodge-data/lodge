"""The scheduler bounds every statement a periodic task runs, on real Postgres.

One task running a very long statement freezes every periodic task and connector
sync behind it, because the scheduler runs them serially on one session.
``run_task`` now applies the task's ``statement_timeout_ms`` to every
transaction the handler's session begins. These tests use real sessions (not
the savepoint ``db_session``) because the subject is how ``SET LOCAL`` behaves
across real commits.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterator
from datetime import datetime, timezone

import pytest
from sqlalchemy import delete, text
from sqlalchemy.engine import Engine
from sqlmodel import Session

import backend.core.ops.scheduled_tasks as task_ops
from backend.core.ops.scheduled_tasks import PeriodicTask, run_task
from backend.core.ops.scheduled_tasks import runtime as runtime_module
from backend.models.operations.scheduled_task_states import ScheduledTaskState
from backend.workers import scheduler

NOW = datetime(2026, 10, 4, 12, 0, 0, tzinfo=timezone.utc)
SLOW_SQL = "SELECT pg_sleep(2)"


@pytest.fixture
def session(engine: Engine) -> Iterator[Session]:
    with Session(engine) as s:
        yield s


@pytest.fixture
def task_names(engine: Engine) -> Iterator[list[str]]:
    """Unique task names for one test; their state rows are deleted afterwards."""
    names: list[str] = []
    yield names
    with Session(engine) as s:
        s.execute(delete(ScheduledTaskState).where(ScheduledTaskState.task_name.in_(names)))
        s.commit()


def _task(names: list[str], handler, *, timeout_ms: int | None) -> PeriodicTask:
    name = f"bound_test_{uuid.uuid4().hex[:12]}"
    names.append(name)
    return PeriodicTask(
        name=name,
        description="statement bound test",
        cron="0 3 * * *",
        handler=handler,
        statement_timeout_ms=timeout_ms,
    )


def _state(engine: Engine, name: str) -> ScheduledTaskState:
    with Session(engine) as s:
        row = s.get(ScheduledTaskState, name)
        assert row is not None
        s.expunge(row)
        return row


def _show_timeout(session: Session) -> str:
    return session.execute(text("SHOW statement_timeout")).scalar_one()


def test_slow_statement_fails_the_task_with_a_clear_error(
    session: Session, engine: Engine, task_names: list[str]
) -> None:
    task = _task(task_names, lambda s: s.execute(text(SLOW_SQL)), timeout_ms=200)

    result = run_task(session, task, now=NOW)

    assert result.last_status == "failure"
    assert result.last_error is not None
    assert "Statement timeout" in result.last_error
    assert "200ms" in result.last_error
    persisted = _state(engine, task.name)
    assert persisted.last_status == "failure"
    assert persisted.last_error == result.last_error
    assert persisted.progress_phase == "failed"
    assert persisted.last_duration_ms is not None and persisted.last_duration_ms < 1500


def test_next_task_in_the_same_tick_still_runs(
    session: Session,
    engine: Engine,
    task_names: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ran: list[str] = []
    slow = _task(task_names, lambda s: s.execute(text(SLOW_SQL)), timeout_ms=200)

    def _next_handler(s: Session) -> None:
        ran.append(_show_timeout(s))

    following = _task(task_names, _next_handler, timeout_ms=200)
    monkeypatch.setattr(task_ops, "get_registry", lambda: [slow, following])
    monkeypatch.setattr(scheduler.settings, "scheduled_tasks_enabled", True)

    run_count = scheduler._tick_scheduled_tasks(session)

    assert run_count == 2
    assert ran == ["200ms"]
    assert _state(engine, slow.name).last_status == "failure"
    assert _state(engine, following.name).last_status == "success"


def test_bound_survives_a_mid_handler_commit(
    session: Session, engine: Engine, task_names: list[str]
) -> None:
    seen: list[str] = []

    def handler(s: Session) -> None:
        seen.append(_show_timeout(s))
        s.commit()
        seen.append(_show_timeout(s))
        s.commit()
        s.execute(text(SLOW_SQL))

    task = _task(task_names, handler, timeout_ms=300)

    result = run_task(session, task, now=NOW)

    assert seen == ["300ms", "300ms"]
    assert result.last_status == "failure"
    assert result.last_error is not None and "Statement timeout" in result.last_error


def test_opted_out_task_is_not_bounded(
    session: Session, engine: Engine, task_names: list[str]
) -> None:
    seen: list[str] = []

    def handler(s: Session) -> None:
        seen.append(_show_timeout(s))
        s.execute(text("SELECT pg_sleep(0.6)"))

    task = _task(task_names, handler, timeout_ms=None)

    result = run_task(session, task, now=NOW)

    assert result.last_status == "success"
    assert seen == [_default_timeout(engine)]


def test_runtime_state_writes_are_not_held_to_the_task_bound(
    session: Session, engine: Engine, task_names: list[str]
) -> None:
    """A handler that leaves its bounded transaction open must not bound the status commit."""
    seen_by_runtime: list[str] = []

    def handler(s: Session) -> None:
        s.execute(text("SELECT 1"))  # leaves a transaction open with the bound set

    task = _task(task_names, handler, timeout_ms=250)
    original_commit = session.commit

    def _commit_spy() -> None:
        seen_by_runtime.append(_show_timeout(session))
        original_commit()

    session.commit = _commit_spy  # type: ignore[method-assign]
    try:
        result = run_task(session, task, now=NOW)
    finally:
        session.commit = original_commit  # type: ignore[method-assign]

    assert result.last_status == "success"
    # claim commit, then the final status commit: neither sees the 250ms bound.
    assert seen_by_runtime[-1] == _default_timeout(engine)
    assert "250ms" not in seen_by_runtime


def test_session_is_usable_for_the_next_task_after_a_timeout(
    session: Session, engine: Engine, task_names: list[str]
) -> None:
    slow = _task(task_names, lambda s: s.execute(text(SLOW_SQL)), timeout_ms=200)
    seen: list[str] = []
    after = _task(task_names, lambda s: seen.append(_show_timeout(s)), timeout_ms=None)

    assert run_task(session, slow, now=NOW).last_status == "failure"
    assert run_task(session, after, now=NOW).last_status == "success"

    assert seen == [_default_timeout(engine)]
    # The first task's state row was committed, not lost to the aborted transaction.
    assert _state(engine, slow.name).last_status == "failure"


def test_handler_that_swallows_a_timeout_leaves_a_working_session(
    session: Session, engine: Engine, task_names: list[str]
) -> None:
    """A per-project sweep that catches the error keeps going and still reports success."""
    from sqlalchemy.exc import OperationalError

    def handler(s: Session) -> None:
        try:
            s.execute(text(SLOW_SQL))
        except OperationalError:
            s.rollback()
        # The bound is re-applied to the transaction begun after the rollback.
        assert _show_timeout(s) == "200ms"

    task = _task(task_names, handler, timeout_ms=200)

    assert run_task(session, task, now=NOW).last_status == "success"


def test_handler_that_leaves_an_aborted_transaction_still_records_success(
    session: Session, engine: Engine, task_names: list[str]
) -> None:
    from sqlalchemy.exc import OperationalError

    def handler(s: Session) -> None:
        try:
            s.execute(text(SLOW_SQL))
        except OperationalError:
            pass  # swallowed without a rollback: the transaction is now aborted

    task = _task(task_names, handler, timeout_ms=200)

    result = run_task(session, task, now=NOW)

    assert result.last_status == "success"
    assert _state(engine, task.name).last_status == "success"


def test_slow_task_logs_a_warning_with_name_and_duration(
    session: Session,
    engine: Engine,
    task_names: list[str],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(runtime_module, "SLOW_TASK_WARNING_SECONDS", 0.2)
    task = _task(task_names, lambda s: s.execute(text("SELECT pg_sleep(0.4)")), timeout_ms=None)

    with caplog.at_level(logging.WARNING, logger=runtime_module.logger.name):
        run_task(session, task, now=NOW)

    messages = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert any(task.name in m and "was slow" in m for m in messages)


def test_fast_task_does_not_log_a_slow_warning(
    session: Session,
    engine: Engine,
    task_names: list[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    task = _task(task_names, lambda s: s.execute(text("SELECT 1")), timeout_ms=1000)

    with caplog.at_level(logging.WARNING, logger=runtime_module.logger.name):
        run_task(session, task, now=NOW)

    assert not [r for r in caplog.records if "was slow" in r.getMessage()]


def test_every_registered_task_has_a_finite_bound() -> None:
    """No task opts out silently: a None here needs a reason in the registry."""
    unbounded = [t.name for t in task_ops.get_registry() if t.statement_timeout_ms is None]
    assert unbounded == []


def _default_timeout(engine: Engine) -> str:
    with Session(engine) as s:
        return _show_timeout(s)
