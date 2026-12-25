"""Every scheduled task run holds a drain lease for exactly its handler.

The nightly ``pg_dump`` runs inside ``run_task`` in the scheduler container.
With no lease, the deploy gate saw nothing to wait for and every deploy
during the dump restarted the scheduler and killed it. The lease names this container, so the
gate holds back only the service running the task, and it stops renewing after the task's
running window so a wedged task cannot hold a deploy indefinitely.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Iterator
from unittest.mock import MagicMock

import pytest

from backend.core.ops.scheduled_tasks import DEFAULT_RUNNING_TIMEOUT, PeriodicTask, run_task
from backend.core.ops.scheduled_tasks import runtime as runtime_module

pytestmark = pytest.mark.unit

NOW = datetime(2026, 10, 10, 3, 0, 0, tzinfo=timezone.utc)


def _session() -> Any:
    session = MagicMock()
    scalars = MagicMock()
    scalars.first.return_value = None
    result = MagicMock()
    result.scalars.return_value = scalars
    session.execute.return_value = result
    return session


@pytest.fixture
def leases(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    taken: list[dict[str, Any]] = []

    @contextmanager
    def _fake_lease(kind: str, **kwargs: Any) -> Iterator[str]:
        record = {"kind": kind, **kwargs, "held": True}
        taken.append(record)
        try:
            yield "job:active:scheduled-task:test"
        finally:
            record["held"] = False

    monkeypatch.setattr(runtime_module, "hold_drain_lease", _fake_lease)
    return taken


def _task(handler, running_timeout: timedelta | None = None) -> PeriodicTask:
    return PeriodicTask(
        name="backup_daily",
        description="",
        cron="0 3 * * *",
        handler=handler,
        running_timeout=running_timeout,
        statement_timeout_ms=None,
    )


def test_lease_is_held_while_the_handler_runs_and_released_after(
    leases: list[dict[str, Any]],
) -> None:
    seen: list[bool] = []
    window = timedelta(minutes=75)  # backup_timeout_seconds + 15 minutes

    result = run_task(_session(), _task(lambda _s: seen.append(leases[0]["held"]), window), now=NOW)

    assert result.last_status == "success"
    assert seen == [True]
    assert leases == [
        {
            "kind": "scheduled-task",
            "label": "task=backup_daily",
            "max_seconds": window.total_seconds(),
            "held": False,
        }
    ]


def test_a_failing_handler_releases_its_lease(leases: list[dict[str, Any]]) -> None:
    def handler(_s: Any) -> None:
        raise RuntimeError("pg_dump exited 1")

    result = run_task(_session(), _task(handler), now=NOW)

    assert result.last_status == "failure"
    assert leases[0]["held"] is False
    assert leases[0]["max_seconds"] == DEFAULT_RUNNING_TIMEOUT.total_seconds()


def test_running_row_records_this_runs_start(leases: list[dict[str, Any]]) -> None:
    """The SLO wedge and reconciliation measure a running row from last_run_at."""
    session = _session()
    started: list[datetime | None] = []

    def handler(_s: Any) -> None:
        started.append(session.add.call_args_list[0].args[0].last_run_at)

    run_task(session, _task(handler), now=NOW)

    assert started == [NOW]


def test_backup_registry_window_covers_the_pg_dump_timeout() -> None:
    from backend.core.ops.scheduled_tasks import get_registry, settings

    backup = next(task for task in get_registry() if task.name == "backup_daily")

    assert backup.running_window() > timedelta(seconds=settings.backup_timeout_seconds)
