"""Branch runs stop stalling silently.

Three things had to become true for this subsystem, and each of them was a
production failure first:

* the lease survives a long blocking call, because it is renewed by a timer
  rather than by the work calling progress back. A merge's branch checks and
  blob scan both run before the first callback, so on a large branch the lease
  died during entirely legitimate work,
* a run that is alive but no longer moving becomes visibly ``stalled``, rather
  than looking exactly like a run that is working,
* recovery never puts a second worker on a live run -- silence is not death,
  and every double-dispatch came from treating it as death.

Every row here is created inside ``project_branch_scope``, because
``project_branch_merge_runs`` is a branch control table: the branch DML guard
narrows every bulk write on it to the selected branch, so a test that claimed
from Main would be asserting against statements that matched nothing.
"""

from __future__ import annotations

import threading
import uuid
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import update
from sqlmodel import Session, col

from backend.core.middleware.tenant_context import get_tenant_id
from backend.core.ontology.branch_scope import current_project_branch_id, project_branch_scope
from backend.core.ops.tasks.system.project_branch_release import (
    run_scheduled_project_branch_release,
)
from backend.core.runtime import (
    FAILURE_DEADLINE_EXCEEDED,
    RunLeaseLost,
    RunPhase,
    force_fail_run,
    report_progress,
    run_health,
    run_lease,
    sweep_run_kind,
)
from backend.models.base import utcnow
from backend.models.project_branches import ProjectBranch, ProjectBranchMergeRun
from backend.models.projects.projects import Project
from backend.modules.project_branches.branches import (
    enqueue_branch_run,
)
from backend.modules.project_branches.merge import claim_branch_run
from backend.modules.project_branches.run_kind import BRANCH_RUN_KIND

pytestmark = pytest.mark.integration

KIND = BRANCH_RUN_KIND


def test_branch_actor_scope_binds_tenant_and_branch() -> None:
    from backend.workers.project_branches import _project_branch_actor_scope

    tenant_id = uuid.uuid4()
    branch_id = uuid.uuid4()

    with _project_branch_actor_scope(tenant_id, branch_id):
        assert get_tenant_id() == tenant_id
        assert current_project_branch_id() == branch_id

    assert get_tenant_id() is None
    assert current_project_branch_id() is None


@pytest.fixture
def branch(db_session: Session, project: Project) -> ProjectBranch:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"branch-{uuid.uuid4().hex[:8]}",
        clock_at=utcnow(),
        status="active",
    )
    db_session.add(branch)
    db_session.commit()
    return branch


def test_force_failed_branch_heartbeat_aborts_zombie_worker(
    db_session: Session,
    session_factory,
    branch: ProjectBranch,
) -> None:
    run = _delete_run(db_session, branch)
    with project_branch_scope(branch.id):
        claimed = claim_branch_run(db_session, run_id=run.id)
        assert claimed is not None
        token = claimed.lease_token
        assert token is not None
        assert force_fail_run(
            db_session,
            KIND,
            run.id,
            error="recovery revoked the branch writer",
            failure_kind=FAILURE_DEADLINE_EXCEEDED,
        )
        db_session.commit()
        with run_lease(
            KIND,
            run.id,
            lease_token=token,
            session_factory=session_factory,
            interval=0.05,
        ) as lease:
            threading.Event().wait(0.15)
            with pytest.raises(RunLeaseLost):
                lease.check()


@pytest.fixture
def dispatched(monkeypatch: pytest.MonkeyPatch) -> list[tuple[uuid.UUID, uuid.UUID]]:
    """Every message the sweep sends, so "zero dispatches" is assertable.

    Patched at the queue, not at the run kind: the kind is a frozen
    descriptor, and the seam that matters is the message actually leaving.
    """

    from backend.workers.project_branches import run_project_branch_actor

    calls: list[tuple[uuid.UUID, uuid.UUID]] = []

    def record(run_id: str, lease_token: str | None = None) -> None:
        calls.append((uuid.UUID(run_id), uuid.UUID(lease_token) if lease_token else None))

    monkeypatch.setattr(run_project_branch_actor, "send", record)
    return calls


def _delete_run(db_session: Session, branch: ProjectBranch) -> ProjectBranchMergeRun:
    """A queued delete run, enqueued through the real entry point."""

    with project_branch_scope(branch.id):
        run = enqueue_branch_run(db_session, branch=branch, action="delete", actor_id=None)
        db_session.commit()
        db_session.refresh(run)
    return run


def _age_run(db_session: Session, branch: ProjectBranch, run_id: uuid.UUID, **values: Any) -> None:
    """Rewrite a run's clocks, the way real time would have."""

    with project_branch_scope(branch.id):
        db_session.execute(
            update(ProjectBranchMergeRun)
            .where(col(ProjectBranchMergeRun.id) == run_id)
            .values(**values),
            execution_options={"synchronize_session": False},
        )
        db_session.commit()


def _reload(db_session: Session, run_id: uuid.UUID) -> ProjectBranchMergeRun:
    run = db_session.get(ProjectBranchMergeRun, run_id)
    assert run is not None
    db_session.refresh(run)
    return run


def test_the_lease_survives_a_long_blocking_call_that_reports_no_progress(
    db_session: Session, branch: ProjectBranch, session_factory: Any
) -> None:
    """The 45-minute DELETE case: alive, working, publishing nothing.

    Renewal used to come from ``publish_progress``, so a worker inside one
    long statement starved its own lease and the sweep dispatched a second
    worker onto the same merge. The timer does not care what the work is doing.
    """

    run = _delete_run(db_session, branch)
    with project_branch_scope(branch.id):
        claimed = claim_branch_run(db_session, run_id=run.id)
    assert claimed is not None
    token = claimed.lease_token
    assert token is not None

    # Backdate the lease so a renewal is observable rather than inferred.
    _age_run(
        db_session,
        branch,
        run.id,
        lease_expires_at=utcnow() + timedelta(seconds=1),
        heartbeat_at=utcnow() - timedelta(minutes=4),
    )

    beat = threading.Event()
    with project_branch_scope(branch.id):
        with run_lease(
            KIND,
            run.id,
            lease_token=token,
            interval=0.05,
            session_factory=session_factory,
        ) as lease:
            # A blocking call with no progress reporting whatsoever.
            beat.wait(0.6)
            assert lease.beats >= 1
            assert not lease.lease_lost.is_set()

    renewed = _reload(db_session, run.id)
    assert renewed.lease_expires_at is not None
    assert renewed.lease_expires_at > utcnow() + timedelta(minutes=4)
    # Renewal touched the liveness clock and nothing else: the progress clock
    # must still show that no work has moved.
    assert renewed.work_units_done == 0


def test_a_live_but_silent_run_becomes_stalled_and_is_never_dispatched(
    db_session: Session, branch: ProjectBranch, dispatched: list[Any]
) -> None:
    """Invariant R1. Silence is visible; only death authorizes a second worker."""

    run = _delete_run(db_session, branch)
    with project_branch_scope(branch.id):
        claimed = claim_branch_run(db_session, run_id=run.id)
    assert claimed is not None

    # Lease fresh (the worker is alive and beating), progress clock stale.
    _age_run(
        db_session,
        branch,
        run.id,
        lease_expires_at=utcnow() + KIND.lease_ttl,
        heartbeat_at=utcnow(),
        progress_at=utcnow() - KIND.stall_after - timedelta(minutes=1),
    )

    for _ in range(5):
        sweep_run_kind(db_session, KIND)

    stalled = _reload(db_session, run.id)
    assert stalled.status == "stalled"
    assert dispatched == []
    assert run_health(KIND, stalled).phase is RunPhase.STALLED


def test_a_stalled_run_that_resumes_goes_back_to_running(
    db_session: Session,
    branch: ProjectBranch,
    dispatched: list[Any],
    session_factory: Any,
) -> None:
    """A run flagged for being slow must not stay branded once it moves."""

    run = _delete_run(db_session, branch)
    with project_branch_scope(branch.id):
        claimed = claim_branch_run(db_session, run_id=run.id)
    assert claimed is not None
    token = claimed.lease_token
    assert token is not None

    _age_run(
        db_session,
        branch,
        run.id,
        lease_expires_at=utcnow() + KIND.lease_ttl,
        progress_at=utcnow() - KIND.stall_after - timedelta(minutes=1),
    )
    sweep_run_kind(db_session, KIND)
    assert _reload(db_session, run.id).status == "stalled"

    with project_branch_scope(branch.id):
        moved = report_progress(
            KIND,
            run.id,
            lease_token=token,
            done=5,
            stage="purging_blobs",
            session_factory=session_factory,
        )
    assert moved is True
    assert _reload(db_session, run.id).status == "running"
    assert dispatched == []


def test_a_stalled_run_still_blocks_a_second_run_on_the_same_branch(
    db_session: Session, branch: ProjectBranch
) -> None:
    """The migration trap: a literal missing from the active set stops blocking.

    If ``stalled`` were not in ``ACTIVE_RUN_STATUSES``, asking to delete the
    branch again would enqueue a second run against a branch a first run is
    still holding.
    """

    run = _delete_run(db_session, branch)
    _age_run(db_session, branch, run.id, status="stalled")

    with project_branch_scope(branch.id):
        again = enqueue_branch_run(db_session, branch=branch, action="delete", actor_id=None)
    assert again.id == run.id


def test_recovery_does_not_dispatch_a_run_whose_lease_is_still_live(
    db_session: Session, branch: ProjectBranch, dispatched: list[Any]
) -> None:
    """A lease that expired seconds ago is not evidence of death."""

    run = _delete_run(db_session, branch)
    with project_branch_scope(branch.id):
        claimed = claim_branch_run(db_session, run_id=run.id)
    assert claimed is not None

    # Past the TTL, but inside the reclaim grace: a worker must miss its beats
    # and then stay silent for another full TTL before anyone may take it.
    _age_run(
        db_session,
        branch,
        run.id,
        lease_expires_at=utcnow() - timedelta(seconds=30),
    )
    sweep_run_kind(db_session, KIND)
    assert dispatched == []


def test_a_dead_delete_run_is_failed_and_the_branch_stays_quarantined_for_retry(
    db_session: Session, branch: ProjectBranch, dispatched: list[Any]
) -> None:
    """An exhausted delete stays quarantined for an explicit fresh retry."""

    run = _delete_run(db_session, branch)
    with project_branch_scope(branch.id):
        claimed = claim_branch_run(db_session, run_id=run.id)
    assert claimed is not None
    assert db_session.get(ProjectBranch, branch.id).status == "deleting"

    _age_run(
        db_session,
        branch,
        run.id,
        lease_expires_at=utcnow() - KIND.reclaim_grace - timedelta(minutes=1),
        attempt_count=KIND.max_attempts,
    )
    sweep_run_kind(db_session, KIND)

    dead = _reload(db_session, run.id)
    assert dead.status == "failed"
    assert dead.failure_kind == "attempt_cap_exceeded"
    assert "attempt" in (dead.error or "")
    assert dispatched == []

    released = run_scheduled_project_branch_release(db_session)
    assert released == 0
    db_session.refresh(branch)
    assert branch.status == "deleting"

    with project_branch_scope(branch.id):
        retry = enqueue_branch_run(db_session, branch=branch, action="delete", actor_id=None)
        db_session.commit()
    assert retry.id != run.id
    assert retry.report == {"quarantine_retry": True, "previous_branch_status": "deleting"}


def test_a_queued_run_whose_message_was_lost_is_dispatched_exactly_once(
    db_session: Session, branch: ProjectBranch, dispatched: list[Any]
) -> None:
    """A dispatch reservation stops a waiting run collecting duplicate messages."""

    run = _delete_run(db_session, branch)
    _age_run(
        db_session,
        branch,
        run.id,
        created_at=utcnow() - KIND.queued_grace - timedelta(minutes=1),
        dispatch_expires_at=utcnow() - timedelta(minutes=1),
    )

    for _ in range(3):
        sweep_run_kind(db_session, KIND)

    assert len(dispatched) == 1
    queued = _reload(db_session, run.id)
    assert queued.status == "queued"
    assert queued.attempt_count == 0
    assert queued.lease_token is None
    assert queued.dispatch_count == 2
    assert dispatched[0] == (run.id, None)


def test_a_run_past_its_deadline_is_failed_naming_the_budget_and_the_work_done(
    db_session: Session,
    branch: ProjectBranch,
    dispatched: list[Any],
    session_factory: Any,
) -> None:
    """The deadline is enforced by clearing the lease, not by asking politely."""

    run = _delete_run(db_session, branch)
    with project_branch_scope(branch.id):
        claimed = claim_branch_run(db_session, run_id=run.id)
    assert claimed is not None
    token = claimed.lease_token
    assert token is not None

    _age_run(
        db_session,
        branch,
        run.id,
        deadline_at=utcnow() - KIND.deadline_grace - timedelta(minutes=1),
        first_claimed_at=utcnow() - timedelta(hours=7),
        work_units_done=17,
        lease_expires_at=utcnow() + KIND.lease_ttl,
    )
    sweep_run_kind(db_session, KIND)

    failed = _reload(db_session, run.id)
    assert failed.status == "failed"
    assert failed.failure_kind == "deadline_exceeded"
    assert "6:00:00" in (failed.error or "")
    assert "17" in (failed.error or "")
    assert failed.lease_token is None
    assert dispatched == []

    # The old owner cannot write to it any more: the cleared token is the fence.
    with project_branch_scope(branch.id):
        with pytest.raises(RunLeaseLost):
            report_progress(
                KIND, run.id, lease_token=token, done=99, session_factory=session_factory
            )

    for _ in range(3):
        sweep_run_kind(db_session, KIND)
    assert dispatched == []
