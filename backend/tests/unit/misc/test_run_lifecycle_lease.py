"""Claiming, fencing and progress: the invariants a second worker breaks.

These pin three failures: a zombie worker stamping a terminal status over a run
somebody else owns, a requeue button putting a second worker on a live merge,
and a progress counter republishing the same number while looking healthy.
"""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session

from backend.core.ontology.branch_scope import project_branch_scope
from backend.core.runtime.dispatch import reserve_dispatch
from backend.core.runtime.lease import (
    REFUSED_ATTEMPT_CAP,
    REFUSED_DEADLINE,
    REFUSED_LEASE_LIVE,
    REFUSED_LEASE_SUPERSEDED,
    Claimed,
    Refused,
    RunLeaseLost,
    adopt_run,
    claim_run,
    complete_run,
    requeue_run,
)
from backend.core.runtime.progress import report_progress
from backend.models.project_branches import ProjectBranch
from backend.tests.unit.misc.run_lifecycle_helpers import (
    RuntimeLifecycleProbeRun,
    ago,
    backdate,
    make_probe_run,
    probe_run_kind,
)


def test_dispatch_reservation_does_not_claim_execution_or_consume_attempt(
    db_session: Session,
) -> None:
    kind = probe_run_kind()
    run = make_probe_run(db_session)

    assert reserve_dispatch(db_session, kind, run.id) is True
    db_session.commit()
    db_session.refresh(run)

    assert run.status == "queued"
    assert run.lease_token is None
    assert run.attempt_count == 0
    assert run.dispatch_count == 1
    assert reserve_dispatch(db_session, kind, run.id) is False


def test_actor_claim_consumes_dispatch_reservation_and_starts_one_attempt(
    db_session: Session,
) -> None:
    kind = probe_run_kind()
    run = make_probe_run(db_session)
    assert reserve_dispatch(db_session, kind, run.id) is True
    db_session.commit()

    first = claim_run(db_session, kind, run.id)
    second = claim_run(db_session, kind, run.id)
    db_session.commit()
    assert isinstance(first, Claimed)
    assert isinstance(second, Refused)
    db_session.refresh(run)
    assert run.attempt_count == 1
    assert run.dispatch_expires_at is None


def test_actor_claim_repairs_a_legacy_negative_attempt_counter(
    db_session: Session,
) -> None:
    kind = probe_run_kind()
    run = make_probe_run(db_session, attempt_count=-75)

    claim = claim_run(db_session, kind, run.id)
    db_session.commit()

    assert isinstance(claim, Claimed)
    assert claim.attempt == 1
    db_session.refresh(run)
    assert run.attempt_count == 1


pytestmark = pytest.mark.integration


def test_a_second_claim_is_refused_while_the_lease_is_live(db_session: Session) -> None:
    kind = probe_run_kind()
    run = make_probe_run(db_session)

    first = claim_run(db_session, kind, run.id)
    db_session.commit()
    assert isinstance(first, Claimed)
    assert first.attempt == 1

    second = claim_run(db_session, kind, run.id)
    db_session.commit()
    assert isinstance(second, Refused)
    assert second.reason == REFUSED_LEASE_LIVE


def test_a_dead_lease_is_reclaimable_and_keeps_the_run_age(db_session: Session) -> None:
    """A reclaim starts a new attempt, not a new run."""

    kind = probe_run_kind()
    run = make_probe_run(db_session)
    first = claim_run(db_session, kind, run.id)
    db_session.commit()
    assert isinstance(first, Claimed)
    db_session.refresh(run)
    first_claimed_at = run.first_claimed_at

    backdate(
        db_session,
        run,
        lease_expires_at=ago(minutes=30),
    )
    second = claim_run(db_session, kind, run.id)
    db_session.commit()
    assert isinstance(second, Claimed)
    assert second.attempt == 2
    assert second.lease_token != first.lease_token

    db_session.refresh(run)
    assert run.first_claimed_at == first_claimed_at


def test_the_previous_owner_cannot_terminalize_a_reclaimed_run(db_session: Session) -> None:
    """Invariant F1: a terminal write is fenced like every other write.

    Without the token predicate this is the zombie that stamps ``completed``
    over a run another worker is halfway through.
    """

    kind = probe_run_kind()
    run = make_probe_run(db_session)
    worker_a = claim_run(db_session, kind, run.id)
    db_session.commit()
    assert isinstance(worker_a, Claimed)

    backdate(db_session, run, lease_expires_at=ago(minutes=30))
    worker_b = claim_run(db_session, kind, run.id)
    db_session.commit()
    assert isinstance(worker_b, Claimed)

    with pytest.raises(RunLeaseLost):
        complete_run(
            db_session,
            kind,
            run.id,
            lease_token=worker_a.lease_token,
            status="completed",
        )
    db_session.rollback()

    db_session.refresh(run)
    assert run.status == "running"
    assert run.lease_token == worker_b.lease_token
    assert run.completed_at is None


def test_a_late_worker_cannot_adopt_a_lease_that_moved_on(db_session: Session) -> None:
    kind = probe_run_kind()
    run = make_probe_run(db_session)
    worker_a = claim_run(db_session, kind, run.id)
    db_session.commit()
    assert isinstance(worker_a, Claimed)

    backdate(db_session, run, lease_expires_at=ago(minutes=30))
    worker_b = claim_run(db_session, kind, run.id)
    db_session.commit()
    assert isinstance(worker_b, Claimed)

    late = adopt_run(db_session, kind, run.id, worker_a.lease_token)
    assert isinstance(late, Refused)
    assert late.reason == REFUSED_LEASE_SUPERSEDED

    on_time = adopt_run(db_session, kind, run.id, worker_b.lease_token)
    assert isinstance(on_time, Claimed)


def test_progress_only_moves_the_progress_clock_when_work_moved(
    db_session: Session, session_factory
) -> None:
    """A loop republishing the same total is not progress.

    This is the branch purge's shape: ``completed``/``total`` were
    loop-invariant, so the row looked alive while nothing
    happened.
    """

    kind = probe_run_kind()
    run = make_probe_run(db_session)
    claim = claim_run(db_session, kind, run.id)
    db_session.commit()
    assert isinstance(claim, Claimed)

    advanced = report_progress(
        kind,
        run.id,
        lease_token=claim.lease_token,
        done=12,
        total=57,
        session_factory=session_factory,
    )
    assert advanced is True
    db_session.refresh(run)
    after_first = run.progress_at
    assert run.work_units_done == 12
    assert run.work_units_total == 57

    repeated = report_progress(
        kind,
        run.id,
        lease_token=claim.lease_token,
        done=12,
        session_factory=session_factory,
    )
    assert repeated is False
    db_session.refresh(run)
    assert run.progress_at == after_first
    assert run.work_units_done == 12


def test_progress_brings_a_stalled_run_back_to_running(
    db_session: Session, session_factory
) -> None:
    kind = probe_run_kind()
    run = make_probe_run(db_session)
    claim = claim_run(db_session, kind, run.id)
    db_session.commit()
    assert isinstance(claim, Claimed)
    backdate(db_session, run, status="stalled")

    assert report_progress(
        kind,
        run.id,
        lease_token=claim.lease_token,
        done=1,
        session_factory=session_factory,
    )
    db_session.refresh(run)
    assert run.status == "running"


def test_progress_from_a_superseded_worker_raises(db_session: Session, session_factory) -> None:
    kind = probe_run_kind()
    run = make_probe_run(db_session)
    worker_a = claim_run(db_session, kind, run.id)
    db_session.commit()
    assert isinstance(worker_a, Claimed)
    backdate(db_session, run, lease_expires_at=ago(minutes=30))
    assert isinstance(claim_run(db_session, kind, run.id), Claimed)
    db_session.commit()

    with pytest.raises(RunLeaseLost):
        report_progress(
            kind,
            run.id,
            lease_token=worker_a.lease_token,
            done=99,
            session_factory=session_factory,
        )


def test_progress_from_native_callback_without_branch_context_still_updates(
    db_session: Session,
    session_factory,
    probe_branch: ProjectBranch,
) -> None:
    """Native callbacks have no ContextVar, but the lease fence still applies."""

    kind = probe_run_kind()
    with project_branch_scope(probe_branch.id):
        run = make_probe_run(
            db_session,
            subject="native-callback",
            project_branch_id=probe_branch.id,
        )
        run_id = run.id
        claim = claim_run(db_session, kind, run_id)
        db_session.commit()
    assert isinstance(claim, Claimed)

    # Simulates DuckDB calling the callback from a native thread: no selected
    # branch is present in this thread's ContextVar.
    assert report_progress(
        kind,
        run_id,
        lease_token=claim.lease_token,
        done=1,
        session_factory=session_factory,
    )

    with project_branch_scope(probe_branch.id):
        db_session.refresh(run)
    assert run.work_units_done == 1


def test_requeue_refuses_to_steal_a_live_lease(db_session: Session) -> None:
    """Invariant F2, and the one deterministic double-dispatch in the product.

    Merge, wait past the lease TTL, click merge again: the second click reset
    a claimed row to ``queued`` and a second worker was dispatched onto a
    merge that was still running.
    """

    kind = probe_run_kind()
    run = make_probe_run(db_session)
    claim = claim_run(db_session, kind, run.id)
    db_session.commit()
    assert isinstance(claim, Claimed)

    assert requeue_run(db_session, kind, run.id) is False
    db_session.commit()
    db_session.refresh(run)
    assert run.status == "running"
    assert run.lease_token == claim.lease_token

    backdate(db_session, run, lease_expires_at=ago(minutes=1))
    assert requeue_run(db_session, kind, run.id) is True
    db_session.commit()
    db_session.refresh(run)
    assert run.status == "queued"
    assert run.lease_token is None


def test_a_claim_is_refused_past_the_deadline_and_past_the_attempt_cap(
    db_session: Session,
) -> None:
    kind = probe_run_kind(max_attempts=2)

    expired = make_probe_run(db_session, subject="expired", deadline_at=ago(minutes=1))
    refusal = claim_run(db_session, kind, expired.id)
    db_session.commit()
    assert isinstance(refusal, Refused)
    assert refusal.reason == REFUSED_DEADLINE

    exhausted = make_probe_run(db_session, subject="exhausted")
    backdate(db_session, exhausted, attempt_count=2)
    capped = claim_run(db_session, kind, exhausted.id)
    db_session.commit()
    assert isinstance(capped, Refused)
    assert capped.reason == REFUSED_ATTEMPT_CAP


def test_a_stalled_run_still_blocks_a_duplicate_active_run(db_session: Session) -> None:
    """The migration trap: a partial index built on the active status set.

    If ``stalled`` is missing from that predicate, a stalled run stops
    blocking enqueue and two concurrent runs execute against one subject.
    """

    make_probe_run(db_session, subject="one-at-a-time", status="stalled")

    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            db_session.add(RuntimeLifecycleProbeRun(subject="one-at-a-time", status="queued"))
            db_session.flush()


def test_a_run_inside_a_branch_is_invisible_from_main(
    db_session: Session, probe_branch: ProjectBranch
) -> None:
    """Branch-scoped rows must be created, and read, inside their scope.

    Pinned because a Main-scoped read returns nothing: a lifecycle test that
    forgot the scope would pass on work that never happened.
    """

    kind = probe_run_kind()
    with project_branch_scope(probe_branch.id):
        run = make_probe_run(
            db_session,
            subject="scoped",
            project_branch_id=probe_branch.id,
        )
        run_id = run.id
        claim = claim_run(db_session, kind, run_id)
        db_session.commit()
        assert isinstance(claim, Claimed)

    refused = claim_run(db_session, kind, run_id)
    db_session.commit()
    assert isinstance(refused, Refused)
    assert refused.reason == "missing"


def test_a_run_kind_validates_its_own_timings() -> None:
    """The relations are declared, and a declaration that cannot hold is rejected."""

    with pytest.raises(ValueError, match="three missed beats"):
        probe_run_kind(heartbeat_interval=timedelta(minutes=3), lease_ttl=timedelta(minutes=5))
    with pytest.raises(ValueError, match="reclaim_grace"):
        probe_run_kind(reclaim_grace=timedelta(minutes=1))
    with pytest.raises(ValueError, match="lock_timeout"):
        probe_run_kind(lock_timeout=timedelta(minutes=1))
    with pytest.raises(ValueError, match="outlive its own deadline"):
        probe_run_kind(statement_timeout=timedelta(hours=2))


def test_a_missing_run_reports_a_reason_rather_than_raising(db_session: Session) -> None:
    kind = probe_run_kind()
    refused = claim_run(db_session, kind, uuid.uuid4())
    assert isinstance(refused, Refused)
    assert refused.reason == "missing"


def test_claims_record_the_delivery_outcome_the_worker_job_reads(db_session: Session) -> None:
    """A refused duplicate is a no-op delivery; a claim is work."""

    from backend.core.runtime import delivery_outcome

    kind = probe_run_kind()
    run = make_probe_run(db_session)

    delivery_outcome.reset()
    assert isinstance(claim_run(db_session, kind, run.id), Claimed)
    db_session.commit()
    assert not delivery_outcome.refused_only()

    delivery_outcome.reset()
    assert isinstance(claim_run(db_session, kind, run.id), Refused)
    db_session.commit()
    assert delivery_outcome.refused_only()

    delivery_outcome.reset()
    assert not delivery_outcome.refused_only()
