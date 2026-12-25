"""Preparation jobs run under a lease across pages and cancellable batches."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import event
from sqlmodel import Session, select

from backend.core.ontology.branch_scope import project_branch_scope
from backend.core.runtime import RunLeaseLost
from backend.models.project_branches import (
    ProjectBranch,
    ProjectBranchChange,
    ProjectBranchCommit,
    ProjectBranchCommitEntry,
)
from backend.models.projects.projects import Project
from backend.modules.project_branches.branches import enqueue_branch_run, request_branch_run_cancel
from backend.modules.project_branches.commit_tree import commit_tree
from backend.modules.project_branches.merge import (
    BranchRunCancelled,
    claim_branch_run,
    complete_branch_run,
    execute_branch_run,
    fail_branch_run,
)
from backend.modules.project_branches.stage_state import (
    is_staged,
    load_stage_state,
    staged_at,
    staged_fingerprint,
)

pytestmark = pytest.mark.integration


def _staged(session: Session, branch: ProjectBranch, rows) -> list[bool]:
    stage = load_stage_state(session, branch.id)
    return [is_staged(row, stage) for row in rows]


@pytest.mark.parametrize("action", ["stage", "unstage"])
def test_prepare_is_one_branch_write_and_restarts_after_interruption(
    db_session: Session,
    project: Project,
    action: str,
) -> None:
    """Staging a branch writes the branch row, never a change row, and is atomic."""

    branch, rows = _seed(db_session, project, "Seek preparation", 2105, staged=action == "unstage")
    run = _enqueue(db_session, branch, action)
    ledger_writes = []

    def capture(_conn, _cursor, statement, parameters, _context, _many):
        if statement.startswith("UPDATE project_branch_changes"):
            ledger_writes.append(statement)

    def interrupt(_stage, completed, _total, _records):
        raise RuntimeError("worker interrupted before the run committed")

    engine = db_session.get_bind()
    event.listen(engine, "before_cursor_execute", capture)
    try:
        with pytest.raises(RuntimeError, match="worker interrupted"):
            execute_branch_run(db_session, run=run, publish_progress=interrupt)
        db_session.rollback()
        db_session.expire_all()
        assert "prepared_count" not in run.report
        assert _staged(db_session, branch, rows) == [action == "unstage"] * len(rows)
        progress = []
        report = execute_branch_run(
            db_session,
            run=run,
            publish_progress=lambda *values: progress.append(values[1]),
        )
        assert progress == [2105]
        assert report["preparation_completed"]
        db_session.expire_all()
        assert _staged(db_session, branch, rows) == [action == "stage"] * len(rows)
        # Unstaging clears the rows that were staged one by one; staging writes none.
        assert len(ledger_writes) == (0 if action == "stage" else 2)
    finally:
        event.remove(engine, "before_cursor_execute", capture)


def _seed(session: Session, project: Project, name: str, count: int, *, staged: bool = False):
    branch = ProjectBranch(tenant_id=project.tenant_id, project_id=project.id, name=name)
    session.add(branch)
    session.flush()
    rows = []
    with project_branch_scope(branch.id):
        for i in range(count):
            resource_id = uuid.uuid4()
            row = ProjectBranchChange(
                tenant_id=project.tenant_id,
                project_id=project.id,
                branch_id=branch.id,
                resource_kind="entity",
                resource_id=resource_id,
                logical_resource_id=resource_id,
                display_name=f"Record {i:04d}",
                after_fingerprint=f"value-{i}",
                staged=staged,
                staged_fingerprint=f"value-{i}" if staged else None,
            )
            session.add(row)
            rows.append(row)
        session.flush()
    session.commit()
    return branch, rows


@pytest.mark.parametrize("interrupt", [False, True])
def test_commit_ledger_batches_remain_atomic(db_session: Session, project: Project, interrupt):
    branch, rows = _seed(db_session, project, "Atomic batches", 2105, staged=True)
    _, other_rows = _seed(db_session, project, "Other branch", 2, staged=True)
    run = _enqueue(db_session, branch, "commit")
    updates = []
    progress = []

    def capture(_conn, _cursor, statement, parameters, _context, _many):
        if statement.startswith("UPDATE project_branch_changes "):
            updates.append((statement, parameters))

    def publish(stage, completed, _total, _records):
        if stage == "recording_commit":
            progress.append(completed)

    def checkpoint():
        if interrupt and progress:
            raise BranchRunCancelled("cancel after ledger batch")

    engine = db_session.get_bind()
    event.listen(engine, "before_cursor_execute", capture)
    try:
        if interrupt:
            with pytest.raises(BranchRunCancelled, match="after ledger batch"):
                execute_branch_run(
                    db_session, run=run, publish_progress=publish, checkpoint=checkpoint
                )
            db_session.rollback()
            db_session.expire_all()
            assert all(row.staged and row.committed_fingerprint is None for row in rows)
            assert not db_session.exec(
                select(ProjectBranchCommit).where(ProjectBranchCommit.branch_id == branch.id)
            ).all()
            assert not db_session.exec(
                select(ProjectBranchCommitEntry).where(
                    ProjectBranchCommitEntry.branch_id == branch.id
                )
            ).all()
            updates.clear()
            progress.clear()
            interrupt = False
        report = execute_branch_run(db_session, run=run, publish_progress=publish)
        db_session.expire_all()
        assert report["preparation_completed"]
        assert all(
            not row.staged and row.committed_fingerprint == row.after_fingerprint for row in rows
        )
        assert all(row.staged and row.committed_fingerprint is None for row in other_rows)
        assert len(updates) == 3
        assert progress == [3105, 4105, 4210]
        key_in = "(project_branch_changes.resource_kind, project_branch_changes.resource_id) IN"
        assert all(key_in in sql for sql, _ in updates)
        # Each batch binds its resource keys: two parameters per change.
        assert [sum(key.startswith("param_") for key in params) // 2 for _, params in updates] == [
            1000,
            1000,
            105,
        ]
    finally:
        event.remove(engine, "before_cursor_execute", capture)


def _enqueue(session, branch, action, actor_id=None):
    with project_branch_scope(branch.id):
        run = enqueue_branch_run(
            session,
            branch=branch,
            action=action,
            actor_id=actor_id,
            message="Freeze all staged records" if action == "commit" else None,
        )
        session.commit()
    assert run.status == "queued"
    assert branch.status == "merging"
    with pytest.raises(RunLeaseLost):
        execute_branch_run(session, run=run)
    claimed = claim_branch_run(session, run_id=run.id)
    assert claimed is not None and claimed.lease_token is not None
    assert claimed.status == "running"
    return claimed


@pytest.mark.parametrize("action", ["stage", "unstage"])
def test_prepare_changes_whole_branch_beyond_page_and_batch(
    db_session: Session,
    project: Project,
    admin_user,
    action: str,
) -> None:
    branch, rows = _seed(db_session, project, "Prepared", 1105, staged=action == "unstage")
    other, other_rows = _seed(db_session, project, "Untouched", 3, staged=action == "unstage")
    run = _enqueue(db_session, branch, action, admin_user.id)
    progress = []
    report = execute_branch_run(
        db_session,
        run=run,
        publish_progress=lambda *values: progress.append(values),
    )
    assert report["prepared_count"] == 1105
    assert report["preparation_completed"] is True
    assert [values[1] for values in progress] == [1105]
    complete_branch_run(db_session, run=run, lease_token=run.lease_token, report=report)
    db_session.expire_all()
    assert run.status == "succeeded"
    assert branch.status == "active" and other.status == "active"
    stage = load_stage_state(db_session, branch.id)
    for row in rows:
        assert is_staged(row, stage) is (action == "stage")
        assert staged_fingerprint(row, stage) == (
            row.after_fingerprint if action == "stage" else None
        )
        assert (staged_at(row, stage) is not None) is (action == "stage")
    assert _staged(db_session, other, other_rows) == [action == "unstage"] * len(other_rows)


def test_commit_worker_freezes_all_staged_rows_and_completes(
    db_session: Session,
    project: Project,
    admin_user,
) -> None:
    branch, rows = _seed(db_session, project, "Commit target", 137, staged=True)
    other, other_rows = _seed(db_session, project, "Other staged branch", 2, staged=True)
    run = _enqueue(db_session, branch, "commit", admin_user.id)
    report = execute_branch_run(db_session, run=run)
    # Retrying after durable preparation must not produce another commit.
    assert execute_branch_run(db_session, run=run) == report
    complete_branch_run(db_session, run=run, lease_token=run.lease_token, report=report)
    db_session.expire_all()
    commit = db_session.get(ProjectBranchCommit, uuid.UUID(report["commit_id"]))
    assert commit is not None
    assert commit.branch_id == branch.id and commit.created_by == admin_user.id
    assert commit.message == "Freeze all staged records"
    commits = db_session.exec(
        select(ProjectBranchCommit).where(ProjectBranchCommit.branch_id == branch.id)
    ).all()
    assert len(commits) == 1
    entries = commit_tree(db_session, commit)
    assert {entry.resource_id for entry in entries} == {row.resource_id for row in rows}
    assert all(
        not row.staged and row.committed_fingerprint == row.after_fingerprint for row in rows
    )
    assert all(row.staged and row.committed_fingerprint is None for row in other_rows)
    assert run.status == "succeeded" and branch.status == other.status == "active"


@pytest.mark.parametrize("action", ["stage", "unstage"])
def test_cancellation_leaves_staging_unchanged_and_releases_branch(
    db_session: Session,
    project: Project,
    action: str,
) -> None:
    branch, rows = _seed(
        db_session, project, "Cancelled preparation", 1105, staged=action == "unstage"
    )
    other, other_rows = _seed(
        db_session, project, "Unaffected preparation", 2, staged=action == "unstage"
    )
    run = _enqueue(db_session, branch, action)
    token = run.lease_token

    def publish(stage, completed, total, records):
        request_branch_run_cancel(db_session, run=run)
        db_session.commit()

    def checkpoint():
        db_session.refresh(run)
        if run.cancel_requested:
            raise BranchRunCancelled("operator cancelled preparation")

    with pytest.raises(BranchRunCancelled):
        execute_branch_run(db_session, run=run, publish_progress=publish, checkpoint=checkpoint)
    db_session.rollback()
    fail_branch_run(
        db_session, run=run, lease_token=token, message="operator cancelled preparation"
    )
    db_session.expire_all()
    assert run.status == "cancelled"
    assert not run.report.get("preparation_completed", False)
    assert branch.status == other.status == "active"
    # Staging is one write: a cancelled run either made it or left nothing.
    staged = _staged(db_session, branch, rows)
    assert staged in ([True] * len(rows), [False] * len(rows))
    assert _staged(db_session, other, other_rows) == [action == "unstage"] * len(other_rows)


@pytest.mark.parametrize("action", ["stage", "unstage", "commit"])
def test_cancel_before_claim_releases_preparation_without_changes(
    db_session: Session,
    project: Project,
    action: str,
) -> None:
    branch, rows = _seed(db_session, project, "Queued cancellation", 2, staged=True)
    with project_branch_scope(branch.id):
        run = enqueue_branch_run(
            db_session,
            branch=branch,
            action=action,
            actor_id=None,
            message="Cancelled commit",
        )
        db_session.commit()
        request_branch_run_cancel(db_session, run=run)
        db_session.commit()
    assert run.status == "cancelled"
    assert branch.status == "active"
    assert all(row.staged for row in rows)
    assert claim_branch_run(db_session, run_id=run.id) is None


def test_running_commit_cancellation_rolls_back_snapshot_and_staging(
    db_session: Session,
    project: Project,
) -> None:
    branch, rows = _seed(db_session, project, "Cancelled commit", 137, staged=True)
    run = _enqueue(db_session, branch, "commit")
    fingerprint_started = False

    def progress(*_values):
        nonlocal fingerprint_started
        fingerprint_started = True

    def checkpoint():
        if fingerprint_started:
            raise BranchRunCancelled("cancel after fingerprint streaming")

    with pytest.raises(BranchRunCancelled):
        execute_branch_run(
            db_session,
            run=run,
            publish_progress=progress,
            checkpoint=checkpoint,
        )
    db_session.rollback()
    db_session.expire_all()
    assert all(row.staged and row.committed_fingerprint is None for row in rows)
    assert (
        db_session.exec(
            select(ProjectBranchCommit).where(ProjectBranchCommit.branch_id == branch.id)
        ).first()
        is None
    )
    assert not run.report.get("preparation_completed")


def test_add_all_reports_missing_current_version_instead_of_skipping(
    db_session: Session,
    project: Project,
) -> None:
    branch, rows = _seed(db_session, project, "Missing current version", 2)
    rows[0].after_fingerprint = None
    rows[0].committed_fingerprint = "previous-version"
    db_session.add(rows[0])
    db_session.commit()
    run = _enqueue(db_session, branch, "stage")
    with pytest.raises(ValueError, match="current version is missing"):
        execute_branch_run(db_session, run=run)
    db_session.rollback()
    db_session.expire_all()
    assert all(not row.staged for row in rows)


@pytest.mark.parametrize("action", ["stage", "commit"])
def test_lost_lease_prevents_preparation_and_report_from_committing(
    db_session: Session,
    project: Project,
    action: str,
) -> None:
    branch, rows = _seed(
        db_session, project, "Lost preparation lease", 137, staged=action == "commit"
    )
    run = _enqueue(db_session, branch, action)

    def lost_fence(_session):
        raise RunLeaseLost("superseded worker")

    with pytest.raises(RunLeaseLost):
        execute_branch_run(db_session, run=run, commit_fence=lost_fence)
    db_session.rollback()
    db_session.expire_all()
    assert all(row.staged is (action == "commit") for row in rows)
    assert all(row.committed_fingerprint is None for row in rows)
    assert (
        db_session.exec(
            select(ProjectBranchCommit).where(ProjectBranchCommit.branch_id == branch.id)
        ).first()
        is None
    )
    assert not run.report.get("preparation_completed")
    assert not run.report.get("prepared_count")
