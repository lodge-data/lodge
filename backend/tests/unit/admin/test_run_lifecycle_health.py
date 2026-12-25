"""``run_health`` is the one place "is this run stalled" is decided.

It has to answer from the row, without a sweep having run, because a read is
allowed to be more current than the last tick, and because the API, the UI and
the agent must not each grow their own opinion.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlmodel import Session

from backend.core.runtime.contract import ACTOR_TIME_LIMIT_MARGIN, RunPhase
from backend.core.runtime.health import run_health
from backend.core.runtime.lease import Claimed, claim_run
from backend.models.base import utcnow
from backend.tests.unit.misc.run_lifecycle_helpers import (
    ago,
    backdate,
    make_probe_run,
    probe_run_kind,
)

pytestmark = pytest.mark.integration


def test_actor_time_limit_stays_behind_the_durable_deadline() -> None:
    kind = probe_run_kind(max_duration=timedelta(hours=24))

    assert kind.actor_time_limit_ms() == int(
        (kind.max_duration + ACTOR_TIME_LIMIT_MARGIN).total_seconds() * 1000
    )


def test_a_freshly_claimed_run_is_running_and_healthy(db_session: Session) -> None:
    kind = probe_run_kind()
    run = make_probe_run(db_session, deadline_at=utcnow() + timedelta(hours=1))
    claim = claim_run(db_session, kind, run.id)
    db_session.commit()
    assert isinstance(claim, Claimed)
    db_session.refresh(run)

    health = run_health(kind, run)
    assert health.phase is RunPhase.RUNNING
    assert health.stalled is False
    assert health.lease_live is True
    assert health.attempt_count == 1
    assert health.max_attempts == kind.max_attempts
    assert health.work_unit == "row"
    assert health.seconds_remaining is not None
    assert 0 < health.seconds_remaining <= kind.max_duration.total_seconds()


def test_a_live_run_that_stopped_reporting_reads_as_stalled_before_the_sweep(
    db_session: Session,
) -> None:
    """0 of 25,748 for eleven minutes must not render as a spinner."""

    kind = probe_run_kind()
    run = make_probe_run(db_session)
    claim = claim_run(db_session, kind, run.id)
    db_session.commit()
    assert isinstance(claim, Claimed)
    backdate(
        db_session,
        run,
        lease_expires_at=utcnow() + kind.lease_ttl,
        progress_at=ago(minutes=11),
        work_units_done=0,
        work_units_total=25748,
    )

    health = run_health(kind, run)
    assert health.status == "running"
    assert health.stalled is True
    assert health.lease_live is True
    assert health.seconds_since_progress is not None
    assert health.seconds_since_progress > kind.stall_after.total_seconds()
    assert health.work_units_done == 0
    assert health.work_units_total == 25748


def test_a_queued_run_past_its_dispatch_window_reads_as_stalled(
    db_session: Session,
) -> None:
    kind = probe_run_kind()
    run = make_probe_run(db_session, created_at=ago(minutes=32))

    health = run_health(kind, run)
    assert health.phase is RunPhase.QUEUED
    assert health.stalled is True
    assert health.lease_live is False


def test_a_pre_adoption_row_with_no_clocks_is_never_declared_stalled(
    db_session: Session,
) -> None:
    """Backward compatibility: NULL means "unknown", never "broken"."""

    kind = probe_run_kind()
    run = make_probe_run(db_session, status="running", created_at=ago(days=3))

    health = run_health(kind, run)
    assert health.phase is RunPhase.RUNNING
    assert health.stalled is False
    assert health.seconds_since_progress is None
    assert health.seconds_remaining is None


def test_a_blocked_run_says_what_is_blocking_it(db_session: Session) -> None:
    kind = probe_run_kind()
    run = make_probe_run(
        db_session,
        blocked_reason="another materialization holds project admission",
    )

    health = run_health(kind, run)
    assert health.blocked_reason == "another materialization holds project admission"
