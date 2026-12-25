"""Terminal fencing, cancellation, and progress for durable branch runs."""

from __future__ import annotations

import threading
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, update
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import project_branch_scope
from backend.core.ops.tasks.system.project_branch_release import (
    run_scheduled_project_branch_release,
)
from backend.core.runtime import (
    FAILURE_DEADLINE_EXCEEDED,
    RunLeaseLost,
    force_fail_run,
    report_progress,
    sweep_run_kind,
)
from backend.models.access.users import User
from backend.models.assets.materializations import AssetMaterialization
from backend.models.base import utcnow
from backend.models.project_branches import ProjectBranch, ProjectBranchMergeRun
from backend.models.projects.projects import Project
from backend.modules.project_branches import purge as branch_purge
from backend.modules.project_branches.branches import (
    enqueue_branch_run,
    request_branch_run_cancel,
)
from backend.modules.project_branches.merge import (
    branch_commit_fence,
    claim_branch_run,
    complete_branch_run,
    fail_branch_run,
)
from backend.tests.unit.branches.test_project_branch_run_lifecycle import (
    KIND,
    _age_run,
    _delete_run,
    _reload,
)
from backend.tests.unit.branches.test_project_branch_run_lifecycle import (
    branch as branch,
)
from backend.tests.unit.branches.test_project_branch_run_lifecycle import (
    dispatched as dispatched,
)

pytestmark = pytest.mark.integration


@dataclass(frozen=True)
class _DurableBranchRun:
    user_id: uuid.UUID
    project_id: uuid.UUID
    branch_id: uuid.UUID
    run_id: uuid.UUID
    lease_token: uuid.UUID
    materialization_id: uuid.UUID


@contextmanager
def _durable_branch_run(engine: Engine) -> Iterator[_DurableBranchRun]:
    """Rows committed outside pytest's savepoint, for real two-connection races."""

    user_id = uuid.uuid4()
    project_id = uuid.uuid4()
    branch_id = uuid.uuid4()
    run_id = uuid.uuid4()
    lease_token = uuid.uuid4()
    materialization_id = uuid.uuid4()
    with Session(engine) as setup:
        setup.add(
            User(
                id=user_id,
                email=f"branch-fence-{user_id}@test.local",
                display_name="Branch fence",
                hashed_password="not-a-real-password-hash",
            )
        )
        setup.flush()
        setup.add(
            Project(
                id=project_id,
                tenant_id=None,
                name=f"Branch fence {project_id}",
                description="before",
                owner_id=user_id,
            )
        )
        setup.flush()
        setup.add(
            ProjectBranch(
                id=branch_id,
                tenant_id=None,
                project_id=project_id,
                name=f"fence-{branch_id}",
                clock_at=utcnow(),
            )
        )
        setup.flush()
        with project_branch_scope(branch_id):
            setup.add(
                ProjectBranchMergeRun(
                    id=run_id,
                    tenant_id=None,
                    project_id=project_id,
                    branch_id=branch_id,
                    action="merge",
                    status="running",
                    stage="merging",
                    lease_token=lease_token,
                    lease_expires_at=utcnow() + KIND.lease_ttl,
                    attempt_count=1,
                    deadline_at=utcnow() + KIND.max_duration,
                )
            )
            setup.add(
                AssetMaterialization(
                    id=materialization_id,
                    tenant_id=None,
                    project_id=project_id,
                    project_branch_id=branch_id,
                    asset_kind="datatable",
                    asset_id=uuid.uuid4(),
                )
            )
            setup.flush()
        # The branch's run holds it from here: only the run writes to it.
        setup.get(ProjectBranch, branch_id).status = "merging"
        setup.commit()

    durable = _DurableBranchRun(
        user_id=user_id,
        project_id=project_id,
        branch_id=branch_id,
        run_id=run_id,
        lease_token=lease_token,
        materialization_id=materialization_id,
    )
    try:
        yield durable
    finally:
        with Session(engine) as cleanup:
            cleanup.info["allow_project_branch_promotion"] = True
            with project_branch_scope(branch_id):
                branch_purge.purge_branch_state(cleanup, branch_id=branch_id)
            branch = cleanup.get(ProjectBranch, branch_id)
            if branch is not None:
                cleanup.delete(branch)
            cleanup.flush()
            project = cleanup.get(Project, project_id)
            if project is not None:
                cleanup.delete(project)
            cleanup.flush()
            user = cleanup.get(User, user_id)
            if user is not None:
                cleanup.delete(user)
            cleanup.commit()


def _revoke_on_another_connection(engine: Engine, durable: _DurableBranchRun) -> None:
    errors: list[BaseException] = []

    def revoke() -> None:
        try:
            with Session(engine) as recovery:
                with project_branch_scope(durable.branch_id):
                    changed = force_fail_run(
                        recovery,
                        KIND,
                        durable.run_id,
                        error="recovery revoked the output writer",
                        failure_kind=FAILURE_DEADLINE_EXCEEDED,
                    )
                    recovery.commit()
                if not changed:
                    raise AssertionError("recovery did not revoke the branch run")
        except BaseException as exc:  # noqa: BLE001 - propagate thread failure below
            errors.append(exc)

    thread = threading.Thread(target=revoke, daemon=True)
    thread.start()
    thread.join(timeout=5)
    if thread.is_alive():
        raise AssertionError("revocation thread did not finish")
    if errors:
        raise errors[0]


def test_revocation_before_promotion_commit_rolls_back_main_output(engine: Engine) -> None:
    with _durable_branch_run(engine) as durable, Session(engine) as worker:
        worker.execute(
            update(Project)
            .where(col(Project.id) == durable.project_id)
            .values(description="zombie promotion")
        )
        _revoke_on_another_connection(engine, durable)

        with project_branch_scope(durable.branch_id):
            with pytest.raises(RunLeaseLost):
                branch_commit_fence(durable.run_id, durable.lease_token)(worker)
        worker.rollback()

        description = worker.exec(
            select(col(Project.description)).where(col(Project.id) == durable.project_id)
        ).one()
        assert description == "before"


def test_revocation_before_purge_batch_commit_rolls_back_delete(
    engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(branch_purge, "PURGE_DELETE_BATCH", 1)
    with _durable_branch_run(engine) as durable, Session(engine) as worker:
        # The run's own session, as ``execute_branch_run`` marks it.
        worker.info["allow_project_branch_promotion"] = True
        fence = branch_commit_fence(durable.run_id, durable.lease_token)
        revoked = False

        def revoke_then_fence(session: Session) -> None:
            nonlocal revoked
            if not revoked:
                revoked = True
                _revoke_on_another_connection(engine, durable)
            fence(session)

        with project_branch_scope(durable.branch_id):
            with pytest.raises(RunLeaseLost):
                branch_purge.purge_branch_state(
                    worker,
                    branch_id=durable.branch_id,
                    commit_between_batches=True,
                    commit_fence=revoke_then_fence,
                )
        worker.rollback()

        with project_branch_scope(durable.branch_id):
            assert worker.get(AssetMaterialization, durable.materialization_id) is not None


def test_a_terminal_write_from_a_superseded_worker_is_refused(
    db_session: Session, branch: ProjectBranch
) -> None:
    """Invariant F1, on the path that used to write by primary key.

    ``complete_branch_run`` had no predicate on the lease at all, so a zombie
    worker could stamp ``succeeded`` over a run somebody else owned.
    """

    run = _delete_run(db_session, branch)
    with project_branch_scope(branch.id):
        first = claim_branch_run(db_session, run_id=run.id)
    assert first is not None
    stale_token = first.lease_token
    assert stale_token is not None

    # Somebody else's lease now.
    _age_run(db_session, branch, run.id, lease_token=uuid.uuid4())

    reloaded = _reload(db_session, run.id)
    with project_branch_scope(branch.id):
        with pytest.raises(RunLeaseLost):
            complete_branch_run(
                db_session,
                run=reloaded,
                lease_token=stale_token,
                report={"action": "delete"},
            )
    db_session.rollback()
    assert _reload(db_session, run.id).status == "running"


def test_failed_delete_worker_keeps_branch_quarantined(
    db_session: Session, branch: ProjectBranch
) -> None:
    run = _delete_run(db_session, branch)
    with project_branch_scope(branch.id):
        claimed = claim_branch_run(db_session, run_id=run.id)
    assert claimed is not None
    token = claimed.lease_token
    assert token is not None

    with project_branch_scope(branch.id):
        fail_branch_run(
            db_session,
            run=_reload(db_session, run.id),
            lease_token=token,
            message="external deletion failed",
        )

    assert _reload(db_session, run.id).status == "failed"
    db_session.refresh(branch)
    assert branch.status == "deleting"


def test_asking_to_merge_twice_cannot_requeue_a_run_a_worker_is_executing(
    db_session: Session, branch: ProjectBranch, dispatched: list[Any]
) -> None:
    """Invariant F2, through the real entry point.

    The reproducible double-dispatch was: start the run, wait out the lease,
    ask again. The second ask reset the claimed row to ``queued`` under a
    worker that was still executing it.
    """

    run = _delete_run(db_session, branch)
    with project_branch_scope(branch.id):
        claimed = claim_branch_run(db_session, run_id=run.id)
    assert claimed is not None
    _age_run(db_session, branch, run.id, lease_expires_at=utcnow() - timedelta(minutes=1))

    with project_branch_scope(branch.id):
        again = enqueue_branch_run(db_session, branch=branch, action="delete", actor_id=None)
        db_session.commit()

    assert again.id == run.id
    still_running = _reload(db_session, run.id)
    assert still_running.status == "running"
    assert still_running.lease_token == claimed.lease_token


def test_cancelling_a_claimed_run_keeps_it_inside_the_lifecycle(
    db_session: Session, branch: ProjectBranch, session_factory: Any
) -> None:
    """``cancelling`` as a status took a run out of every sweep's reach.

    A run that cannot heartbeat, report or be reclaimed while it is winding
    down is a branch that stays locked if the wind-down wedges.
    """

    run = _delete_run(db_session, branch)
    with project_branch_scope(branch.id):
        claimed = claim_branch_run(db_session, run_id=run.id)
    assert claimed is not None
    token = claimed.lease_token
    assert token is not None

    with project_branch_scope(branch.id):
        request_branch_run_cancel(db_session, run=_reload(db_session, run.id))
        db_session.commit()

    cancelling = _reload(db_session, run.id)
    assert cancelling.cancel_requested is True
    assert cancelling.status == "running"
    assert cancelling.stage == "cancelling"

    # Still leased, so it can still say where it got to.
    with project_branch_scope(branch.id):
        assert (
            report_progress(
                KIND, run.id, lease_token=token, done=3, session_factory=session_factory
            )
            is True
        )


def test_cancelling_a_run_nobody_claimed_ends_it_and_frees_the_branch(
    db_session: Session, branch: ProjectBranch
) -> None:
    """There is nothing to ask to stop, so it stops here."""

    run = _delete_run(db_session, branch)
    assert db_session.get(ProjectBranch, branch.id).status == "deleting"

    with project_branch_scope(branch.id):
        request_branch_run_cancel(db_session, run=_reload(db_session, run.id))
        db_session.commit()

    cancelled = _reload(db_session, run.id)
    assert cancelled.status == "cancelled"
    db_session.refresh(branch)
    assert branch.status == "active"


def test_cancelling_queued_merge_cleanup_keeps_branch_quarantined(
    db_session: Session,
    branch: ProjectBranch,
) -> None:
    branch.status = "merging"
    branch.merged_at = utcnow()
    db_session.add(branch)
    with project_branch_scope(branch.id):
        run = ProjectBranchMergeRun(
            tenant_id=branch.tenant_id,
            project_id=branch.project_id,
            branch_id=branch.id,
            action="merge",
            status="queued",
            stage="queued",
            report={"cleanup_retry": True},
        )
        db_session.add(run)
        db_session.commit()
        request_branch_run_cancel(db_session, run=run)
        db_session.commit()

    db_session.refresh(branch)
    assert run.status == "cancelled"
    assert branch.status == "merging"


def test_recovery_reaches_a_run_inside_a_branch_that_is_merging(
    db_session: Session, branch: ProjectBranch, dispatched: list[Any]
) -> None:
    """A branch entering ``merging`` used to switch recovery off for itself.

    The scopes the sweep visits came from branches in status ``active`` only,
    so the two subsystems that flip a branch out of ``active`` were exactly the
    ones recovery could not reach.
    """

    with project_branch_scope(branch.id):
        run = enqueue_branch_run(db_session, branch=branch, action="delete", actor_id=None)
        db_session.commit()
    branch.status = "merging"
    db_session.add(branch)
    db_session.commit()

    _age_run(
        db_session,
        branch,
        run.id,
        created_at=utcnow() - KIND.queued_grace - timedelta(minutes=1),
        dispatch_expires_at=utcnow() - timedelta(minutes=1),
    )
    sweep_run_kind(db_session, KIND)

    assert [call[0] for call in dispatched] == [run.id]


def test_a_promoted_branch_with_failed_cleanup_stays_quarantined(
    db_session: Session, branch: ProjectBranch
) -> None:
    """Promotion commits partway through a merge, and that is irreversible.

    Releasing such a branch to ``active`` would offer a second merge of work
    already sitting in Main; calling it ``merged`` would hide unfinished
    cleanup. It must remain ``merging`` for cleanup-only retry.
    """

    with project_branch_scope(branch.id):
        db_session.execute(
            update(ProjectBranchMergeRun)
            .where(col(ProjectBranchMergeRun.branch_id) == branch.id)
            .values(status="failed"),
            execution_options={"synchronize_session": False},
        )
    branch.status = "merging"
    branch.merged_at = utcnow()
    db_session.add(branch)
    db_session.commit()

    assert run_scheduled_project_branch_release(db_session) == 0
    db_session.refresh(branch)
    assert branch.status == "merging"


def test_a_purge_that_republishes_the_same_counters_does_not_look_busy(
    db_session: Session, branch: ProjectBranch, session_factory: Any
) -> None:
    """The progress clock moves only when a counter actually moved.

    ``purge.py`` republished a loop-invariant stage plan on every batch, so a
    purge wedged on a lock read as healthy for twenty-five minutes.
    """

    run = _delete_run(db_session, branch)
    with project_branch_scope(branch.id):
        claimed = claim_branch_run(db_session, run_id=run.id)
    assert claimed is not None
    token = claimed.lease_token
    assert token is not None

    with project_branch_scope(branch.id):
        assert (
            report_progress(
                KIND, run.id, lease_token=token, done=12, session_factory=session_factory
            )
            is True
        )
    first = _reload(db_session, run.id).progress_at

    with project_branch_scope(branch.id):
        assert (
            report_progress(
                KIND, run.id, lease_token=token, done=12, session_factory=session_factory
            )
            is False
        )
    assert _reload(db_session, run.id).progress_at == first
