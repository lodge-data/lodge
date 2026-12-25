"""Tests for the SLO service."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from backend.core.ops.scheduled_tasks import DEFAULT_RUNNING_TIMEOUT, PeriodicTask
from backend.models.operations.scheduled_task_states import ScheduledTaskState
from backend.modules.slo.service import (
    STATUS_FAILING,
    STATUS_HEALTHY,
    STATUS_RUNNING,
    STATUS_STALE,
    STATUS_UNKNOWN,
    compute_overview,
    compute_task_status,
)

pytestmark = pytest.mark.unit


def _task(
    name: str = "probe",
    cron: str = "*/5 * * * *",
    enabled: bool = True,
    running_timeout: timedelta | None = None,
) -> PeriodicTask:
    """Minimal PeriodicTask for tests. Handler is never called — the
    status computation is pure and doesn't invoke it."""
    return PeriodicTask(
        name=name,
        description="probe desc",
        cron=cron,
        handler=lambda s: None,
        enabled=enabled,
        running_timeout=running_timeout,
    )


def _state(
    task_name: str = "probe",
    last_run_at: datetime | None = None,
    last_status: str | None = None,
    last_error: str | None = None,
    next_run_at: datetime | None = None,
    last_duration_ms: int | None = None,
) -> ScheduledTaskState:
    return ScheduledTaskState(
        task_name=task_name,
        last_run_at=last_run_at,
        last_status=last_status,
        last_error=last_error,
        last_duration_ms=last_duration_ms,
        next_run_at=next_run_at,
    )


NOW = datetime(2026, 4, 24, 12, 0, 0, tzinfo=timezone.utc)


class TestComputeTaskStatus:
    def test_disabled_task_always_healthy(self) -> None:
        """A disabled task never runs, but flagging it as stale
        would dilute the operator's problem count. Always healthy
        so the only ``stale`` rows are ones that SHOULD have run."""
        row = compute_task_status(
            _task(enabled=False),
            _state(
                last_run_at=NOW - timedelta(hours=48),
                last_status="success",
                next_run_at=NOW - timedelta(hours=47, minutes=55),
            ),
            NOW,
        )
        assert row.status == STATUS_HEALTHY

    def test_no_state_yields_unknown(self) -> None:
        """Registered but never run. scheduler hasn't ticked yet —
        classic cold-start."""
        row = compute_task_status(_task(), None, NOW)
        assert row.status == STATUS_UNKNOWN
        assert row.last_run_at is None
        assert row.stale_threshold_at is None

    def test_fresh_success_is_healthy(self) -> None:
        """Ran 1 minute ago, next run in 4 minutes, 5-minute cron.
        Nowhere near stale."""
        row = compute_task_status(
            _task(),
            _state(
                last_run_at=NOW - timedelta(minutes=1),
                last_status="success",
                next_run_at=NOW + timedelta(minutes=4),
            ),
            NOW,
        )
        assert row.status == STATUS_HEALTHY
        # stale threshold = next_run + one interval = NOW + 4m + 5m
        assert row.stale_threshold_at == NOW + timedelta(minutes=9)

    def test_success_but_overdue_flips_to_stale(self) -> None:
        """Last success was ages ago, next_run was supposed to fire
        10 minutes ago, 5-minute cron. We grant one extra interval
        after next_run_at; that threshold is now 5 minutes in the
        past → stale."""
        last = NOW - timedelta(minutes=15)
        nxt = NOW - timedelta(minutes=10)
        row = compute_task_status(
            _task(),
            _state(last_run_at=last, last_status="success", next_run_at=nxt),
            NOW,
        )
        assert row.status == STATUS_STALE
        assert row.stale_threshold_at == nxt + timedelta(minutes=5)

    def test_failure_is_failing_regardless_of_age(self) -> None:
        """A fresh failure is still a failure — operator needs to
        see the red regardless of how recently the task ran."""
        row = compute_task_status(
            _task(),
            _state(
                last_run_at=NOW - timedelta(seconds=30),
                last_status="failure",
                last_error="boom",
                next_run_at=NOW + timedelta(minutes=5),
            ),
            NOW,
        )
        assert row.status == STATUS_FAILING
        assert row.last_error == "boom"

    def test_running_within_wedge_is_running(self) -> None:
        """Running but inside the wedge — `DEFAULT_RUNNING_TIMEOUT - 1s` — is
        still the normal in-progress state. Derived from the constant
        so a future relax of the default is caught deterministically
        (the pinned tests below would both pass if the wedge was
        silently widened)."""
        row = compute_task_status(
            _task(),
            _state(
                last_run_at=NOW - DEFAULT_RUNNING_TIMEOUT + timedelta(seconds=1),
                last_status="running",
            ),
            NOW,
        )
        assert row.status == STATUS_RUNNING

    def test_running_at_wedge_boundary_is_stale(self) -> None:
        """Exactly at the wedge boundary — ``now >= wedge`` — flips
        to stale. Locking in the ``>=`` vs ``>`` choice."""
        row = compute_task_status(
            _task(),
            _state(last_run_at=NOW - DEFAULT_RUNNING_TIMEOUT, last_status="running"),
            NOW,
        )
        assert row.status == STATUS_STALE

    def test_running_past_wedge_is_stale(self) -> None:
        """A task stuck in 'running' beyond the wedge almost certainly
        means the scheduler crashed mid-task. Flip to stale so the
        operator knows to investigate the scheduler, not the
        handler."""
        row = compute_task_status(
            _task(),
            _state(
                last_run_at=NOW - DEFAULT_RUNNING_TIMEOUT - timedelta(minutes=5),
                last_status="running",
                next_run_at=NOW - DEFAULT_RUNNING_TIMEOUT,
            ),
            NOW,
        )
        assert row.status == STATUS_STALE

    def test_per_task_running_timeout_overrides_default(self) -> None:
        """``backup_daily`` registers running_timeout=1h15m because
        pg_dump legitimately runs close to its 1-hour ceiling. The
        SLO service must honor the per-task override, not clamp to
        the 30-minute default, or every large-database operator gets
        a spurious nightly stale."""
        row = compute_task_status(
            _task(running_timeout=timedelta(hours=1, minutes=15)),
            _state(
                last_run_at=NOW - timedelta(minutes=45),
                last_status="running",
            ),
            NOW,
        )
        # 45 minutes > 30 min default, but < 1h15m override → still running.
        assert row.status == STATUS_RUNNING

    def test_per_task_running_timeout_still_flips_when_exceeded(self) -> None:
        """The override isn't a bypass — past 1h15m it still flips."""
        row = compute_task_status(
            _task(running_timeout=timedelta(hours=1, minutes=15)),
            _state(
                last_run_at=NOW - timedelta(hours=2),
                last_status="running",
            ),
            NOW,
        )
        assert row.status == STATUS_STALE

    def test_queued_run_inside_its_window_is_in_flight(self) -> None:
        """A worker-dispatched task (``backup_daily``) sits ``queued`` until a
        worker starts it. That is in flight, not a success."""
        row = compute_task_status(
            _task(running_timeout=timedelta(hours=3, minutes=15)),
            _state(last_run_at=NOW - timedelta(minutes=5), last_status="queued"),
            NOW,
        )
        assert row.status == STATUS_RUNNING
        assert row.stale_threshold_at == NOW - timedelta(minutes=5) + timedelta(hours=3, minutes=15)

    def test_queued_run_never_started_flips_stale(self) -> None:
        """A lost worker message must not read healthy until the next cron
        period: past the running window it is stale, exactly when the
        scheduler reconciles it."""
        row = compute_task_status(
            _task(cron="0 3 * * *", running_timeout=timedelta(hours=3, minutes=15)),
            _state(
                last_run_at=NOW - timedelta(hours=4),
                last_status="queued",
                next_run_at=NOW + timedelta(hours=20),
            ),
            NOW,
        )
        assert row.status == STATUS_STALE

    def test_last_error_dsn_password_scrubbed(self) -> None:
        """psycopg2 / SQLAlchemy exception strings embed DSN
        credentials. Admin-gated viewers still shouldn't see raw
        passwords — redact before the service returns."""
        raw = (
            'FATAL: password authentication failed for user "u" '
            "(postgresql://u:supersecret@db:5432/lodge)"
        )
        row = compute_task_status(
            _task(),
            _state(
                last_run_at=NOW - timedelta(minutes=1),
                last_status="failure",
                last_error=raw,
                next_run_at=NOW + timedelta(minutes=4),
            ),
            NOW,
        )
        assert row.last_error is not None
        assert "supersecret" not in row.last_error
        assert "postgresql://u:***@db:5432" in row.last_error

    def test_failing_task_still_gets_stale_threshold(self) -> None:
        """Even a failing task has a stale threshold. If the scheduler
        stops running it entirely, the operator needs to know the
        scheduler itself is broken, not just the handler."""
        last = NOW - timedelta(minutes=10)
        nxt = NOW - timedelta(minutes=5)
        row = compute_task_status(
            _task(),
            _state(last_run_at=last, last_status="failure", next_run_at=nxt),
            NOW,
        )
        assert row.status == STATUS_FAILING
        # Still surfaces the threshold so UI can show "scheduler
        # should have retried by N ago."
        assert row.stale_threshold_at == nxt + timedelta(minutes=5)

    def test_naive_datetime_does_not_crash(self) -> None:
        """Some psycopg2/SQLite paths produce tz-naive datetimes.
        A naive read must not blow the comparison (would otherwise
        500 the whole overview page)."""
        naive = NOW.replace(tzinfo=None) - timedelta(minutes=1)
        row = compute_task_status(
            _task(),
            ScheduledTaskState(
                task_name="probe",
                last_run_at=naive,
                last_status="success",
                next_run_at=naive + timedelta(minutes=5),
            ),
            NOW,
        )
        # Coerced to UTC, should classify as healthy.
        assert row.status == STATUS_HEALTHY
        assert row.last_run_at is not None
        assert row.last_run_at.tzinfo is not None

    def test_zero_interval_falls_back_to_grace_window(self) -> None:
        """Clock skew can produce next_run_at == last_run_at; the
        computed interval would be zero, and ``threshold = next + 0``
        would flag the task stale instantly. The service falls back
        to the generic grace window so a skew row renders sensibly."""
        ts = NOW - timedelta(seconds=30)
        row = compute_task_status(
            _task(),
            _state(last_run_at=ts, last_status="success", next_run_at=ts),
            NOW,
        )
        # With the 1-hour grace, 30 seconds is well within healthy.
        assert row.status == STATUS_HEALTHY


class TestComputeOverview:
    def test_summary_rolls_up_counts(self) -> None:
        tasks = [_task(name="a"), _task(name="b"), _task(name="c"), _task(name="d")]
        states = {
            "a": _state(
                task_name="a",
                last_run_at=NOW - timedelta(minutes=1),
                last_status="success",
                next_run_at=NOW + timedelta(minutes=4),
            ),
            "b": _state(
                task_name="b",
                last_run_at=NOW - timedelta(minutes=30),
                last_status="failure",
                last_error="bad",
                next_run_at=NOW - timedelta(minutes=25),
            ),
            "c": _state(
                task_name="c",
                last_run_at=NOW - timedelta(minutes=15),
                last_status="success",
                next_run_at=NOW - timedelta(minutes=10),
            ),
            # 'd' has no state → unknown
        }
        overview = compute_overview(tasks, states, NOW)
        assert overview.summary.total == 4
        assert overview.summary.healthy == 1  # a
        assert overview.summary.failing == 1  # b
        assert overview.summary.stale == 1  # c
        assert overview.summary.unknown == 1  # d
        assert overview.summary.running == 0
        assert len(overview.tasks) == 4

    def test_preserves_registry_order(self) -> None:
        """Task order matches the registry; UI relies on a stable
        ordering so a refresh doesn't reshuffle rows."""
        tasks = [_task(name="z"), _task(name="a"), _task(name="m")]
        overview = compute_overview(tasks, {}, NOW)
        assert [t.task_name for t in overview.tasks] == ["z", "a", "m"]
