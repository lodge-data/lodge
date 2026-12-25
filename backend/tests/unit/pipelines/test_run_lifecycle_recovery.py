"""Recovery reclaims the dead and refuses the living.

Invariant R1 is what this file exists for: the progress clock can move a run
to ``stalled`` and can trip the deadline, but it can never authorize a second
dispatch. Every double-dispatch came from reading silence as
death, so the assertion that matters in the first test is not the status --
it is that the dispatcher was never called.
"""

from __future__ import annotations

import uuid
from dataclasses import replace
from typing import Any

import pytest
from sqlmodel import Session

from backend.core.ontology.branch_scope import (
    current_project_branch_id,
    project_branch_scope,
)
from backend.core.runtime.contract import (
    FAILURE_ATTEMPT_CAP_EXCEEDED,
    FAILURE_DEADLINE_EXCEEDED,
    FAILURE_INTERRUPTED,
    InterruptedRunVerdict,
)
from backend.core.runtime.lease import Claimed, claim_run
from backend.core.runtime.metrics import RUN_RECOVERY_DISPATCHES, RUN_RECOVERY_TURNS
from backend.core.runtime.recovery import sweep_run_kind, sweep_runs
from backend.models.base import utcnow
from backend.models.project_branches import ProjectBranch
from backend.tests.unit.misc.run_lifecycle_helpers import (
    ago,
    backdate,
    make_probe_run,
    probe_run_kind,
)

pytestmark = pytest.mark.integration


def test_a_live_worker_that_stopped_progressing_is_flagged_and_never_dispatched(
    db_session: Session, dispatches
) -> None:
    """The 45-minute DELETE: the process is alive, the work is wedged.

    Reclaiming here is what put a second worker onto a live merge, whose
    writes then blocked on the first worker's locks. So the run becomes
    visibly ``stalled`` and stays exactly where it is.
    """

    kind = probe_run_kind()
    run = make_probe_run(db_session)
    claim = claim_run(db_session, kind, run.id)
    db_session.commit()
    assert isinstance(claim, Claimed)

    # Liveness fresh, progress stale: the heartbeat is beating and nothing is
    # moving.
    backdate(
        db_session,
        run,
        lease_expires_at=utcnow() + kind.lease_ttl,
        progress_at=ago(minutes=45),
    )

    for _ in range(5):
        outcome = sweep_run_kind(db_session, kind)

    db_session.refresh(run)
    assert run.status == "stalled"
    assert run.lease_token == claim.lease_token
    assert dispatches == [], "a stalled run must never be dispatched again"
    assert outcome.dispatched == 0


def test_a_stalled_run_returns_to_running_when_progress_resumes(
    db_session: Session, dispatches
) -> None:
    kind = probe_run_kind()
    run = make_probe_run(db_session)
    claim = claim_run(db_session, kind, run.id)
    db_session.commit()
    assert isinstance(claim, Claimed)
    backdate(
        db_session,
        run,
        status="stalled",
        lease_expires_at=utcnow() + kind.lease_ttl,
        progress_at=utcnow(),
    )

    sweep_run_kind(db_session, kind)

    db_session.refresh(run)
    assert run.status == "running"
    assert dispatches == []


def test_a_dead_lease_is_dispatched_exactly_once(db_session: Session, dispatches) -> None:
    """Evidence of death, and the reclaim keeps the run's identity intact."""

    kind = probe_run_kind()
    run = make_probe_run(db_session)
    claim = claim_run(db_session, kind, run.id)
    db_session.commit()
    assert isinstance(claim, Claimed)
    db_session.refresh(run)
    first_claimed_at = run.first_claimed_at
    deadline_at = run.deadline_at

    backdate(
        db_session,
        run,
        lease_expires_at=ago(minutes=30),
    )

    outcome = sweep_run_kind(db_session, kind)
    assert outcome.dispatched == 1
    assert len(dispatches) == 1
    assert dispatches[0]["run_id"] == run.id
    assert dispatches[0]["project_branch_id"] is None

    db_session.refresh(run)
    assert run.status == "queued"
    assert run.attempt_count == 1
    assert run.lease_token is None
    assert run.dispatch_count == 1
    assert run.first_claimed_at == first_claimed_at
    assert deadline_at is None
    assert run.deadline_at is not None

    # The reclaim took the lease, so the very next tick has nothing to do.
    sweep_run_kind(db_session, kind)
    assert len(dispatches) == 1


def test_a_run_past_its_deadline_is_failed_with_a_reason_and_never_dispatched(
    db_session: Session, dispatches
) -> None:
    kind = probe_run_kind()
    run = make_probe_run(db_session)
    claim = claim_run(db_session, kind, run.id)
    db_session.commit()
    assert isinstance(claim, Claimed)
    backdate(
        db_session,
        run,
        deadline_at=ago(minutes=30),
        work_units_done=17,
        work_units_total=25748,
    )

    outcome = sweep_run_kind(db_session, kind)
    assert outcome.deadline_failures == 1

    db_session.refresh(run)
    assert run.status == "failed"
    assert run.failure_kind == FAILURE_DEADLINE_EXCEEDED
    assert run.completed_at is not None
    # Clearing the lease is what fences a worker that can never reach a
    # checkpoint: its next write matches nothing and it aborts.
    assert run.lease_token is None
    assert run.error is not None
    assert str(kind.max_duration) in run.error
    assert "17 of 25748 rows done" in run.error

    for _ in range(3):
        sweep_run_kind(db_session, kind)
    assert dispatches == []


def _baseline_kind(**overrides: Any) -> Any:
    """A probe kind that, like Main compaction, carries progress across runs.

    ``work_units_done`` is cumulative for the *subject*, seeded at some
    nonzero value before the run under test even starts (``carried_over`` is
    the probe's stand-in for ``work_units_done_at_start``), so the tests
    below can never pass by accident just because ``work_units_done`` alone
    happens to be nonzero.
    """

    return probe_run_kind(
        deadline_continues_status="completed",
        deadline_continues_progress_floor=0,
        deadline_continues_stage="incomplete",
        progress_baseline_field="carried_over",
        **overrides,
    )


def test_a_deadline_breach_with_progress_continues_instead_of_failing_when_declared(
    db_session: Session, dispatches
) -> None:
    """A kind that opted into ``deadline_continues_status`` (Main compaction's
    policy) is not failed for reaching the budget mid-progress: the sweep
    terminalizes it with that status and no ``failure_kind``, and never
    dispatches it again (a terminal row is not the sweep's to redispatch --
    the subsystem's own admission does that).

    ``work_units_done`` carries 1,000,000 units from runs before this one
    (``carried_over``), with 500 more done in this run: a cumulative counter
    that was already nonzero before this run started must not by itself look
    like progress.
    """

    kind = _baseline_kind()
    run = make_probe_run(db_session)
    claim = claim_run(db_session, kind, run.id)
    db_session.commit()
    assert isinstance(claim, Claimed)
    backdate(
        db_session,
        run,
        deadline_at=ago(minutes=30),
        carried_over=1_000_000,
        work_units_done=1_000_500,
        work_units_total=157497859,
    )

    outcome = sweep_run_kind(db_session, kind)
    assert outcome.deadline_continued == 1
    assert outcome.deadline_failures == 0

    db_session.refresh(run)
    assert run.status == "completed"
    assert run.stage == "incomplete"
    assert run.failure_kind is None
    assert run.completed_at is not None
    assert run.lease_token is None
    assert run.error is not None and "work continues" in run.error
    assert dispatches == []


def test_a_deadline_breach_with_only_carried_over_progress_still_fails(
    db_session: Session, dispatches
) -> None:
    """The floor is measured against THIS run's own contribution, not the

    cumulative counter. A run that carried 1,000,000 units in from earlier
    runs and relabelled zero more of its own is exactly the bug this
    guards against: every run after the first would always read
    ``work_units_done > 0`` on a cumulative counter, so a genuinely stuck run
    would never fail again after its subject's first successful slice.
    """

    kind = _baseline_kind()
    run = make_probe_run(db_session)
    claim = claim_run(db_session, kind, run.id)
    db_session.commit()
    assert isinstance(claim, Claimed)
    backdate(
        db_session,
        run,
        deadline_at=ago(minutes=30),
        carried_over=1_000_000,
        work_units_done=1_000_000,
        work_units_total=157497859,
    )

    outcome = sweep_run_kind(db_session, kind)
    assert outcome.deadline_continued == 0
    assert outcome.deadline_failures == 1

    db_session.refresh(run)
    assert run.status == "failed"
    assert run.failure_kind == FAILURE_DEADLINE_EXCEEDED
    assert dispatches == []


def test_a_deadline_breach_with_zero_progress_and_no_carried_baseline_still_fails(
    db_session: Session, dispatches
) -> None:
    """A run that died before ever recording a baseline (``carried_over`` is

    still NULL, e.g. the worker crashed before its first progress write) is
    treated as zero progress this run, never as "the baseline is missing so
    count the whole cumulative total".
    """

    kind = _baseline_kind()
    run = make_probe_run(db_session)
    claim = claim_run(db_session, kind, run.id)
    db_session.commit()
    assert isinstance(claim, Claimed)
    backdate(
        db_session,
        run,
        deadline_at=ago(minutes=30),
        carried_over=None,
        work_units_done=1_000_000,
        work_units_total=157497859,
    )

    outcome = sweep_run_kind(db_session, kind)
    assert outcome.deadline_continued == 0
    assert outcome.deadline_failures == 1

    db_session.refresh(run)
    assert run.status == "failed"
    assert run.failure_kind == FAILURE_DEADLINE_EXCEEDED


def test_a_dead_run_out_of_attempts_is_failed_rather_than_retried_forever(
    db_session: Session, dispatches
) -> None:
    kind = probe_run_kind(max_attempts=2)
    run = make_probe_run(db_session)
    claim = claim_run(db_session, kind, run.id)
    db_session.commit()
    assert isinstance(claim, Claimed)
    backdate(
        db_session,
        run,
        attempt_count=2,
        lease_expires_at=ago(minutes=30),
    )

    outcome = sweep_run_kind(db_session, kind)
    assert outcome.attempt_cap_failures == 1

    db_session.refresh(run)
    assert run.status == "failed"
    assert run.failure_kind == FAILURE_ATTEMPT_CAP_EXCEEDED
    assert run.error is not None
    assert "2 of 2 attempts" in run.error
    assert dispatches == []


def test_a_dead_run_its_kind_rules_unsafe_fails_with_the_kinds_reason(
    db_session: Session, dispatches
) -> None:
    """A kind that knows why a dead attempt must not replay says so, instead
    of the attempt budget's generic "abandoned" failure."""
    kind = probe_run_kind(
        max_attempts=1,
        interrupted_run_verdict=lambda run: InterruptedRunVerdict(
            error="interrupted; check what it changed"
        ),
    )
    run = make_probe_run(db_session)
    assert isinstance(claim_run(db_session, kind, run.id), Claimed)
    db_session.commit()
    backdate(db_session, run, lease_expires_at=ago(minutes=30))

    outcome = sweep_run_kind(db_session, kind)

    assert (outcome.interrupted_failures, outcome.attempt_cap_failures) == (1, 0)
    db_session.refresh(run)
    assert (run.status, run.failure_kind) == ("failed", FAILURE_INTERRUPTED)
    assert run.error == "interrupted; check what it changed"
    assert dispatches == []


def test_a_dead_run_its_kind_rules_replayable_gets_its_attempt_back(
    db_session: Session, dispatches
) -> None:
    """Killed without recording its interrupt (SIGKILL past the shutdown
    grace), an attempt the kind shows changed nothing is not charged."""
    kind = probe_run_kind(
        max_attempts=1,
        interrupted_run_verdict=lambda run: InterruptedRunVerdict(),
    )
    run = make_probe_run(db_session)
    assert isinstance(claim_run(db_session, kind, run.id), Claimed)
    db_session.commit()
    backdate(db_session, run, lease_expires_at=ago(minutes=30))

    outcome = sweep_run_kind(db_session, kind)

    assert (outcome.dispatched, outcome.attempt_cap_failures) == (1, 0)
    db_session.refresh(run)
    assert (run.status, run.attempt_count) == ("queued", 0)
    assert [d["run_id"] for d in dispatches] == [run.id]


def test_a_kind_without_an_opinion_keeps_the_attempt_budget(
    db_session: Session, dispatches
) -> None:
    kind = probe_run_kind(max_attempts=1, interrupted_run_verdict=lambda run: None)
    run = make_probe_run(db_session)
    assert isinstance(claim_run(db_session, kind, run.id), Claimed)
    db_session.commit()
    backdate(db_session, run, lease_expires_at=ago(minutes=30))

    outcome = sweep_run_kind(db_session, kind)

    assert outcome.attempt_cap_failures == 1
    db_session.refresh(run)
    assert run.failure_kind == FAILURE_ATTEMPT_CAP_EXCEEDED
    assert dispatches == []


def test_a_legacy_claimed_row_without_a_token_is_not_stranded(
    db_session: Session, dispatches
) -> None:
    kind = probe_run_kind(max_attempts=3)
    run = make_probe_run(
        db_session,
        status="running",
        lease_token=None,
        lease_expires_at=None,
        attempt_count=0,
    )

    outcome = sweep_run_kind(db_session, kind)

    assert outcome.dispatched == 1
    db_session.refresh(run)
    assert run.status == "queued"
    assert run.attempt_count == 1
    assert run.lease_token is None
    assert len(dispatches) == 1


def test_recovery_repairs_a_negative_attempt_counter_before_redispatch(
    db_session: Session, dispatches
) -> None:
    kind = probe_run_kind(max_attempts=3)
    run = make_probe_run(
        db_session,
        status="running",
        lease_token=uuid.uuid4(),
        lease_expires_at=ago(minutes=30),
        attempt_count=-74,
    )

    outcome = sweep_run_kind(db_session, kind)

    assert outcome.dispatched == 1
    db_session.refresh(run)
    assert run.status == "queued"
    # It was already running, so recovery preserves the truthful minimum of
    # one consumed execution before offering it again.
    assert run.attempt_count == 1
    assert len(dispatches) == 1


def test_a_queued_run_nobody_picked_up_is_flagged_and_then_dispatched(
    db_session: Session, dispatches
) -> None:
    """A lost queue message: no lease was ever taken, so age is the evidence."""

    kind = probe_run_kind()
    run = make_probe_run(db_session, created_at=ago(minutes=30))

    outcome = sweep_run_kind(db_session, kind)
    assert outcome.stalled == 0
    assert outcome.dispatched == 1

    db_session.refresh(run)
    assert run.status == "queued"
    assert run.attempt_count == 0
    assert run.dispatch_count == 1
    assert len(dispatches) == 1


def test_a_run_that_waited_its_turn_is_not_counted_as_unanswered(
    db_session: Session, dispatches
) -> None:
    """The unclaimed-run alert must mean no worker is taking the work."""

    def sent(counter: Any) -> float:
        return counter.labels(kind=kind.name)._value.get()

    kind = probe_run_kind()
    run = make_probe_run(db_session)
    unanswered, waited = sent(RUN_RECOVERY_DISPATCHES), sent(RUN_RECOVERY_TURNS)
    backdate(
        db_session,
        run,
        created_at=ago(minutes=30),
        dispatch_expires_at=ago(minutes=1),
        blocked_reason="another run holds admission",
    )

    assert sweep_run_kind(db_session, kind).dispatched == 1
    assert (sent(RUN_RECOVERY_DISPATCHES), sent(RUN_RECOVERY_TURNS)) == (unanswered, waited + 1)

    # That offer was sent to a free slot. Nobody claiming it is a real miss.
    backdate(db_session, run, dispatch_expires_at=ago(minutes=1))
    assert sweep_run_kind(db_session, kind).dispatched == 1
    assert (sent(RUN_RECOVERY_DISPATCHES), sent(RUN_RECOVERY_TURNS)) == (
        unanswered + 1,
        waited + 1,
    )
    assert len(dispatches) == 2


def test_a_run_cancelled_by_an_operator_is_not_re_dispatched(
    db_session: Session, dispatches
) -> None:
    kind = probe_run_kind()
    run = make_probe_run(db_session)
    claim = claim_run(db_session, kind, run.id)
    db_session.commit()
    assert isinstance(claim, Claimed)
    backdate(
        db_session,
        run,
        lease_expires_at=ago(minutes=30),
        cancel_requested_at=utcnow(),
    )

    sweep_run_kind(db_session, kind)
    assert dispatches == []


def test_recovery_reaches_a_run_inside_a_merging_branch(
    db_session: Session, probe_branch: ProjectBranch
) -> None:
    """A branch entering ``merging`` used to switch recovery off inside it.

    That is exactly backwards: the run that moved the branch into ``merging``
    is the run most likely to need reclaiming, and while it is wedged there is
    no route out of the branch at all.
    """

    observed_dispatches: list[dict[str, uuid.UUID | None]] = []

    def observe_dispatch(*, run_id: uuid.UUID, project_branch_id: uuid.UUID | None) -> None:
        observed_dispatches.append(
            {
                "run_id": run_id,
                "project_branch_id": project_branch_id,
                "ambient_branch_id": current_project_branch_id(),
            }
        )

    kind = replace(probe_run_kind(), dispatch=observe_dispatch)
    with project_branch_scope(probe_branch.id):
        run = make_probe_run(
            db_session,
            subject="branch-merge",
            project_branch_id=probe_branch.id,
        )
        run_id = run.id
        claim = claim_run(db_session, kind, run_id)
        db_session.commit()
        assert isinstance(claim, Claimed)
        backdate(db_session, run, lease_expires_at=ago(minutes=30))

    probe_branch.status = "merging"
    db_session.add(probe_branch)
    db_session.commit()

    outcome = sweep_run_kind(db_session, kind)

    assert outcome.dispatched == 1
    assert observed_dispatches == [
        {
            "run_id": run_id,
            "project_branch_id": probe_branch.id,
            "ambient_branch_id": probe_branch.id,
        }
    ]
    assert current_project_branch_id() is None
    with project_branch_scope(probe_branch.id):
        db_session.refresh(run)
        assert run.attempt_count == 1
        assert run.status == "queued"


def test_the_explicit_sweep_runs_every_adopted_kind(
    db_session: Session, register_probe_kind, dispatches
) -> None:
    """The periodic sweep receives its adopter list explicitly."""

    kind = register_probe_kind()
    run = make_probe_run(db_session)
    claim = claim_run(db_session, kind, run.id)
    db_session.commit()
    assert isinstance(claim, Claimed)
    backdate(db_session, run, lease_expires_at=ago(minutes=30))

    outcomes = sweep_runs(db_session, kinds=(kind,))

    by_kind = {outcome.kind: outcome for outcome in outcomes}
    assert "runtime_probe" in by_kind
    assert by_kind["runtime_probe"].dispatched == 1
    assert len(dispatches) == 1


def test_recovery_budget_truncation_is_visible(db_session: Session, dispatches) -> None:
    """``LIMIT 20`` used to truncate with no signal at all."""

    kind = probe_run_kind(recovery_budget=1)
    for index in range(3):
        make_probe_run(
            db_session,
            subject=f"budget-{index}",
            created_at=ago(minutes=30),
        )

    outcome = sweep_run_kind(db_session, kind)

    assert outcome.dispatched == 1
    assert outcome.truncated is True


def test_actionable_scope_selection_advances_past_budget_across_ticks(
    db_session: Session,
    project,
    dispatches,
) -> None:
    """Processed scopes leave the frontier so later tenant scopes are not starved."""

    kind = probe_run_kind(recovery_budget=2)
    run_ids = set()
    for index in range(4):
        branch = ProjectBranch(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name=f"fairness-{index}",
            clock_at=utcnow(),
        )
        db_session.add(branch)
        db_session.commit()
        db_session.refresh(branch)
        with project_branch_scope(branch.id):
            run = make_probe_run(
                db_session,
                subject=f"fairness-{index}",
                project_branch_id=branch.id,
                created_at=ago(minutes=30),
            )
            run_ids.add(run.id)

    first = sweep_run_kind(db_session, kind)
    second = sweep_run_kind(db_session, kind)

    assert first.dispatched == 2
    assert first.truncated is True
    assert second.dispatched == 2
    assert {dispatch["run_id"] for dispatch in dispatches} == run_ids


def test_ineligible_low_uuid_scopes_do_not_hide_a_recoverable_scope(
    db_session: Session,
    project,
    dispatches,
) -> None:
    """Archived scopes cannot consume the limited recovery frontier."""

    kind = probe_run_kind(recovery_budget=1)
    for index, branch_id in enumerate((uuid.UUID(int=1), uuid.UUID(int=2))):
        branch = ProjectBranch(
            id=branch_id,
            tenant_id=project.tenant_id,
            project_id=project.id,
            name=f"ineligible-{index}",
            clock_at=utcnow(),
        )
        db_session.add(branch)
        db_session.commit()
        with project_branch_scope(branch.id):
            make_probe_run(
                db_session,
                subject=f"ineligible-{index}",
                project_branch_id=branch.id,
                created_at=ago(minutes=30),
            )
        branch.status = "archived"
        db_session.add(branch)
        db_session.commit()

    recoverable = ProjectBranch(
        id=uuid.UUID(int=3),
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="recoverable-after-ineligible",
        clock_at=utcnow(),
    )
    db_session.add(recoverable)
    db_session.commit()
    with project_branch_scope(recoverable.id):
        expected = make_probe_run(
            db_session,
            subject="recoverable-after-ineligible",
            project_branch_id=recoverable.id,
            created_at=ago(minutes=30),
        )
        expected_id = expected.id
    recoverable_id = recoverable.id

    outcome = sweep_run_kind(db_session, kind)

    assert outcome.dispatched == 1
    assert dispatches == [
        {"run_id": expected_id, "project_branch_id": recoverable_id},
    ]


def test_sustained_backlog_in_one_scope_does_not_starve_another(
    db_session: Session,
    project,
    dispatches,
) -> None:
    """Every selected scope receives a slice of the global per-tick budget."""

    kind = probe_run_kind(recovery_budget=2)
    low_scope = ProjectBranch(
        id=uuid.UUID(int=10),
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="sustained-low-scope",
        clock_at=utcnow(),
    )
    later_scope = ProjectBranch(
        id=uuid.UUID(int=20),
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="later-scope",
        clock_at=utcnow(),
    )
    db_session.add(low_scope)
    db_session.add(later_scope)
    db_session.commit()

    with project_branch_scope(low_scope.id):
        for index in range(8):
            make_probe_run(
                db_session,
                subject=f"low-backlog-{index}",
                project_branch_id=low_scope.id,
                created_at=ago(minutes=30),
            )
    later_run_ids = set()
    with project_branch_scope(later_scope.id):
        for index in range(3):
            run = make_probe_run(
                db_session,
                subject=f"later-backlog-{index}",
                project_branch_id=later_scope.id,
                created_at=ago(minutes=30),
            )
            later_run_ids.add(run.id)

    for tick in range(3):
        outcome = sweep_run_kind(db_session, kind)
        assert outcome.dispatched == 2, f"tick {tick} did not use its recovery budget"

    later_dispatches = {
        dispatch["run_id"]
        for dispatch in dispatches
        if dispatch["project_branch_id"] == later_scope.id
    }
    assert later_dispatches == later_run_ids


def test_a_queued_run_whose_offer_is_still_undelivered_is_not_sent_again(
    db_session: Session, dispatches, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A message waiting behind a long run is not lost; a second would only queue behind it."""

    from backend.core.runtime.pending_offers import PendingOfferScan

    kind = probe_run_kind(offer_actor=lambda: object())
    run = make_probe_run(db_session, created_at=ago(minutes=30))
    monkeypatch.setattr(PendingOfferScan, "run_ids", lambda self, actor, max_age: {run.id})

    outcome = sweep_run_kind(db_session, kind)

    assert outcome.dispatched == 0
    assert outcome.offers_pending == 1
    assert dispatches == []
    db_session.refresh(run)
    # The reservation is renewed, so the next sweep waits a full TTL again.
    assert run.dispatch_expires_at is not None
    assert run.dispatch_expires_at > utcnow()


def test_an_unknown_offer_state_dispatches_as_before(
    db_session: Session, dispatches, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.core.runtime.pending_offers import PendingOfferScan

    kind = probe_run_kind(offer_actor=lambda: object())
    make_probe_run(db_session, created_at=ago(minutes=30))
    monkeypatch.setattr(PendingOfferScan, "run_ids", lambda self, actor, max_age: None)

    outcome = sweep_run_kind(db_session, kind)

    assert outcome.dispatched == 1
    assert outcome.offers_pending == 0
    assert len(dispatches) == 1


def test_an_actor_that_cannot_load_dispatches_as_before(db_session: Session, dispatches) -> None:
    def broken() -> Any:
        raise ImportError("actor module unavailable")

    kind = probe_run_kind(offer_actor=broken)
    make_probe_run(db_session, created_at=ago(minutes=30))

    outcome = sweep_run_kind(db_session, kind)

    assert outcome.dispatched == 1
    assert len(dispatches) == 1


def test_only_runs_with_an_undelivered_offer_are_held(
    db_session: Session, dispatches, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.core.runtime.pending_offers import PendingOfferScan

    kind = probe_run_kind(offer_actor=lambda: object())
    waiting = make_probe_run(db_session, subject="waiting", created_at=ago(minutes=30))
    lost = make_probe_run(db_session, subject="lost", created_at=ago(minutes=30))
    monkeypatch.setattr(PendingOfferScan, "run_ids", lambda self, actor, max_age: {waiting.id})

    outcome = sweep_run_kind(db_session, kind)

    assert outcome.offers_pending == 1
    assert outcome.dispatched == 1
    assert [d["run_id"] for d in dispatches] == [lost.id]
