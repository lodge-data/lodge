"""The heartbeat has to beat while the worker is blocked, and never on cancel.

The failure being pinned: a worker alive inside one long statement starved its
own lease, because renewal was driven by progress callbacks and the work had
no callback to make. Recovery then dispatched a second worker onto the same
merge, whose writes blocked on the first one's locks.

These tests never touch the database from the main thread while the beat
thread is running: the test session is a single connection shared by both, and
concurrent use of one SQLAlchemy Session is not supported. Blocking with
``time.sleep`` is the faithful shape anyway -- the point is that the beat does
not need the worker to do anything at all.
"""

from __future__ import annotations

import time

import pytest
from sqlmodel import Session

from backend.core.runtime.heartbeat import RunDeadlineExceeded, run_lease
from backend.core.runtime.lease import Claimed, RunLeaseLost, claim_run
from backend.models.base import utcnow
from backend.tests.unit.misc.run_lifecycle_helpers import (
    ago,
    backdate,
    make_probe_run,
    probe_run_kind,
)

pytestmark = pytest.mark.integration

#: Fast enough that a test finishes in well under a second, slow enough that
#: the beat thread is not hammering one pooled connection.
BEAT = 0.05


def test_the_lease_is_renewed_while_the_worker_blocks(
    db_session: Session, session_factory
) -> None:
    """No progress is reported for the whole block, and the lease still lives."""

    kind = probe_run_kind()
    run = make_probe_run(db_session)
    claim = claim_run(db_session, kind, run.id)
    db_session.commit()
    assert isinstance(claim, Claimed)
    db_session.refresh(run)
    claimed_heartbeat_at = run.heartbeat_at
    claimed_expires_at = run.lease_expires_at
    claimed_progress_at = run.progress_at

    with run_lease(
        kind,
        run.id,
        lease_token=claim.lease_token,
        session_factory=session_factory,
        interval=BEAT,
    ) as lease:
        # Stands in for the 45-minute DELETE: one blocking call, no
        # checkpoints, nothing the work can call back into.
        time.sleep(BEAT * 8)
        beats = lease.beats

    assert beats >= 2, "the beat must not depend on the work making progress"
    assert not lease.lease_lost.is_set()

    db_session.refresh(run)
    assert run.heartbeat_at > claimed_heartbeat_at
    assert run.lease_expires_at > claimed_expires_at
    # The liveness clock moved and the progress clock did not. That
    # separation is the whole design: this run is alive AND not progressing.
    assert run.progress_at == claimed_progress_at


def test_a_beat_that_loses_the_lease_reports_it_and_keeps_recording(
    db_session: Session, session_factory
) -> None:
    """Lease loss becomes a signal to the worker, not a silent no-op."""

    kind = probe_run_kind()
    run = make_probe_run(db_session)
    worker_a = claim_run(db_session, kind, run.id)
    db_session.commit()
    assert isinstance(worker_a, Claimed)

    backdate(db_session, run, lease_expires_at=ago(minutes=30))
    worker_b = claim_run(db_session, kind, run.id)
    db_session.commit()
    assert isinstance(worker_b, Claimed)

    with run_lease(
        kind,
        run.id,
        lease_token=worker_a.lease_token,
        session_factory=session_factory,
        interval=BEAT,
    ) as lease:
        time.sleep(BEAT * 4)
        assert lease.lease_lost.is_set()
        with pytest.raises(RunLeaseLost):
            lease.check()

    db_session.refresh(run)
    assert run.lease_token == worker_b.lease_token


def test_the_beat_signals_the_deadline_for_a_cooperative_unwind(
    db_session: Session, session_factory
) -> None:
    """The worker gets to stop itself before the sweep terminalizes it."""

    kind = probe_run_kind()
    run = make_probe_run(db_session)
    claim = claim_run(db_session, kind, run.id)
    db_session.commit()
    assert isinstance(claim, Claimed)
    backdate(db_session, run, deadline_at=ago(seconds=1))

    with run_lease(
        kind,
        run.id,
        lease_token=claim.lease_token,
        session_factory=session_factory,
        interval=BEAT,
    ) as lease:
        time.sleep(BEAT * 4)
        assert lease.deadline.is_set()
        with pytest.raises(RunDeadlineExceeded):
            lease.check()


def test_the_beat_outlives_a_cancellation_request(
    db_session: Session, session_factory
) -> None:
    """Cancellation is delivered to the work, never to the heartbeat.

    Killing the beat on cancel is what produced "the row reads cancelled and
    the worker is still committing deletes": the lease expired under a live
    worker, the sweep terminalized the row, and the single-flight index freed
    up for a concurrent run against the same subject.
    """

    kind = probe_run_kind()
    run = make_probe_run(db_session)
    claim = claim_run(db_session, kind, run.id)
    db_session.commit()
    assert isinstance(claim, Claimed)
    backdate(db_session, run, cancel_requested_at=utcnow())
    db_session.refresh(run)
    expires_before = run.lease_expires_at

    with run_lease(
        kind,
        run.id,
        lease_token=claim.lease_token,
        session_factory=session_factory,
        interval=BEAT,
    ) as lease:
        time.sleep(BEAT * 6)
        beats = lease.beats

    assert beats >= 2
    assert not lease.lease_lost.is_set()
    db_session.refresh(run)
    assert run.lease_expires_at > expires_before


def test_the_heartbeats_own_transaction_is_bounded(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A beat that waits forever on a lock is a beat that reports death.

    The beat is one indexed UPDATE by primary key, so the only way it takes
    seconds is that a work transaction has the run row locked and has not
    committed. Waiting there parks a connection from a pool of three, and
    three parked beats cost every run in the process its liveness, which the
    sweep then reads as three dead workers and reclaims. Failing the beat
    instead logs, escalates and retries, well inside the lease TTL.

    ``SET LOCAL`` and not ``SET``: a session-level ceiling would ride the
    pooled connection into whatever checks it out next.
    """

    from sqlalchemy import text

    from backend.core.runtime import sessions

    monkeypatch.setattr(sessions, "heartbeat_engine", lambda: db_session.get_bind().engine)

    read = text(
        "SELECT current_setting('statement_timeout'), current_setting('lock_timeout')"
    )
    with sessions.heartbeat_session() as beat_session:
        assert beat_session.execute(read).one() == ("5s", "5s")
        # Ending the transaction restores both, which is what makes these SET
        # LOCAL rather than SET: a plain SET would survive here and ride the
        # pooled connection into whatever checks it out next.
        beat_session.rollback()
        statement_timeout, lock_timeout = beat_session.execute(read).one()

    assert statement_timeout != "5s"
    assert lock_timeout != "5s"


def test_progress_and_cancellation_transaction_is_bounded(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Control-plane work gets its own bounded connection, not the work pool."""

    from sqlalchemy import text

    from backend.core.runtime import sessions

    monkeypatch.setattr(sessions, "progress_engine", lambda: db_session.get_bind().engine)

    read = text(
        "SELECT current_setting('statement_timeout'), current_setting('lock_timeout')"
    )
    with sessions.progress_session() as progress_session:
        assert progress_session.execute(read).one() == ("5s", "5s")
        progress_session.rollback()
        statement_timeout, lock_timeout = progress_session.execute(read).one()

    assert statement_timeout != "5s"
    assert lock_timeout != "5s"
