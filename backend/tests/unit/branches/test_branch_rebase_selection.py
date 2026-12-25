"""Selected rebases must not hydrate or change unrelated branch edits."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import event
from sqlmodel import Session, select

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.entities import Entity
from backend.models.project_branches import (
    ProjectBranch,
    ProjectBranchChange,
    ProjectBranchCommit,
    ProjectBranchCommitEntry,
)
from backend.models.projects.projects import Project
from backend.modules.project_branches.branch_checks import NAMED_MODELS
from backend.modules.project_branches.branch_rebase_bulk import rebase_selected_changes
from backend.modules.project_branches.copy_on_write import ensure_working_copy
from backend.modules.project_branches.rebase import rebase_branch_edits
from backend.tests.support.owner_privileges import schema_owner

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "invalid", ["foreign", "modified", "staged", "head", "entry", "resolution"]
)
def test_worker_rebase_rejects_unreviewed_selection(db_session: Session, project: Project, invalid):
    branch_id, ids = _edits(db_session, project)
    branch = db_session.get(ProjectBranch, branch_id)
    change = db_session.exec(
        select(ProjectBranchChange).where(
            ProjectBranchChange.branch_id == branch_id, ProjectBranchChange.resource_id == ids[0]
        )
    ).one()
    assert branch is not None
    parent = ProjectBranchCommit(
        project_id=project.id,
        tenant_id=project.tenant_id,
        branch_id=branch.id,
        message="Review",
        tree_fingerprint="a" * 64,
        seq=1,
    )
    db_session.add(parent)
    change.committed_fingerprint = change.after_fingerprint
    if invalid == "modified":
        change.after_fingerprint = "changed"
    if invalid == "staged":
        change.staged = True
    branch.status = "merging"
    db_session.add(change)
    db_session.add(branch)
    db_session.commit()
    db_session.info["allow_project_branch_promotion"] = True
    try:
        with selected_branch_scope(branch_id), pytest.raises(ValueError):
            rebase_selected_changes(
                db_session,
                branch=branch,
                expected_commit_id=uuid.uuid4() if invalid == "head" else parent.id,
                change_ids=[uuid.uuid4() if invalid == "foreign" else change.id],
                resolutions={change.id: {"keep": "branch"}} if invalid == "resolution" else {},
                actor_id=None,
                checkpoint=lambda: None,
                progress=lambda *_: pytest.fail("invalid selection must not publish progress"),
            )
        db_session.rollback()
    finally:
        db_session.info.pop("allow_project_branch_promotion", None)
    with selected_branch_scope(branch_id):
        assert db_session.get(Entity, ids[0]).canonical_name == "Original 0"


def test_rebase_migration_preserves_existing_audit(db_session: Session, project: Project):
    import importlib

    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from sqlalchemy.exc import IntegrityError

    from backend.models.project_branches import ProjectBranchMergeRun

    migration = importlib.import_module("backend.migrations.versions.0586_branch_rebase_runs")
    branch = ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name="Migration")
    db_session.add(branch)
    db_session.flush()
    run = ProjectBranchMergeRun(
        project_id=project.id, tenant_id=project.tenant_id, branch_id=branch.id, action="rebase"
    )
    db_session.add(run)
    db_session.commit()
    connection = db_session.connection()
    with schema_owner(connection), Operations.context(MigrationContext.configure(connection)):
        with pytest.raises(IntegrityError), connection.begin_nested():
            migration.downgrade()
        assert db_session.get(ProjectBranchMergeRun, run.id) is not None
        db_session.delete(run)
        db_session.flush()
        migration.downgrade()
        migration.upgrade()
    db_session.commit()


def test_inline_rebase_refuses_oversized_selection_before_writing(
    db_session: Session, project: Project
):
    branch = ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name="Large rebase")
    db_session.add(branch)
    db_session.flush()
    for index in range(1001):
        db_session.add(
            ProjectBranchChange(
                project_id=project.id,
                tenant_id=project.tenant_id,
                branch_id=branch.id,
                # The size guard runs before resource-kind resolution. These
                # are synthetic ledger rows, not copies of real entities.
                resource_kind="test_resource",
                resource_id=uuid.uuid4(),
                logical_resource_id=uuid.uuid4(),
                display_name=str(index),
                after_fingerprint="a" * 64,
            )
        )
    db_session.commit()
    with selected_branch_scope(branch.id), pytest.raises(ValueError, match="background rebase"):
        rebase_branch_edits(db_session, branch=branch, named_models=NAMED_MODELS, actor_id=None)


def _edits(session: Session, project: Project) -> tuple[uuid.UUID, list[uuid.UUID]]:
    branch = ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name="selection")
    session.add(branch)
    session.commit()
    ids = []
    for index in range(3):
        main = Entity(
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="org",
            canonical_name=f"Original {index}",
        )
        session.add(main)
        session.commit()
        with selected_branch_scope(branch.id):
            working = ensure_working_copy(
                session, main, resource_kind="entity", display_name=main.canonical_name
            )
            session.commit()
            ids.append(working.id)
        main.canonical_name = f"Updated {index}"
        session.add(main)
        session.commit()
    return branch.id, ids


@pytest.mark.parametrize("empty", [False, True])
def test_selection_bounds_hydration_and_writes(db_session: Session, project: Project, empty: bool):
    branch_id, ids = _edits(db_session, project)
    db_session.expunge_all()
    branch = db_session.get(ProjectBranch, branch_id)
    assert branch is not None
    hydrated = []

    def loaded(_session, obj):
        if isinstance(obj, ProjectBranchChange):
            hydrated.append(obj.resource_id)

    event.listen(db_session, "loaded_as_persistent", loaded)
    try:
        with selected_branch_scope(branch_id):
            outcomes = rebase_branch_edits(
                db_session,
                branch=branch,
                named_models=NAMED_MODELS,
                actor_id=None,
                resource_ids=set() if empty else {ids[0]},
            )
            db_session.commit()
    finally:
        event.remove(db_session, "loaded_as_persistent", loaded)
    assert set(hydrated) == (set() if empty else {ids[0]})
    assert len(outcomes) == (0 if empty else 1)
    with selected_branch_scope(branch_id):
        for index, resource_id in enumerate(ids):
            row = db_session.get(Entity, resource_id)
            assert row is not None
            expected = "Updated" if not empty and index == 0 else "Original"
            assert row.canonical_name == f"{expected} {index}"


def test_resolution_outside_selection_is_not_silently_ignored(
    db_session: Session, project: Project
):
    branch_id, ids = _edits(db_session, project)
    branch = db_session.get(ProjectBranch, branch_id)
    assert branch is not None
    excluded = db_session.exec(
        select(ProjectBranchChange).where(
            ProjectBranchChange.branch_id == branch_id, ProjectBranchChange.resource_id == ids[1]
        )
    ).one()
    with selected_branch_scope(branch_id), pytest.raises(ValueError, match="not copy-on-write"):
        rebase_branch_edits(
            db_session,
            branch=branch,
            named_models=NAMED_MODELS,
            actor_id=None,
            resource_ids={ids[0]},
            resolutions={excluded.id: "branch"},
        )
    with selected_branch_scope(branch_id):
        selected = db_session.get(Entity, ids[0])
        assert selected is not None
        assert selected.canonical_name == "Original 0"


@pytest.mark.parametrize("cancel", [False, True])
def test_worker_rebase_is_atomic_and_preserves_commit(
    db_session: Session, project: Project, cancel
):
    branch_id, ids = _edits(db_session, project)
    branch = db_session.get(ProjectBranch, branch_id)
    assert branch is not None
    changes = list(
        db_session.exec(
            select(ProjectBranchChange)
            .where(ProjectBranchChange.branch_id == branch_id)
            .order_by(ProjectBranchChange.id)
        )
    )
    commit = ProjectBranchCommit(
        project_id=project.id,
        tenant_id=project.tenant_id,
        branch_id=branch_id,
        message="Reviewed edits",
        tree_fingerprint="a" * 64,
        seq=1,
    )
    db_session.add(commit)
    db_session.flush()
    for change in changes:
        change.committed_fingerprint = change.after_fingerprint
        db_session.add(change)
        db_session.add(
            ProjectBranchCommitEntry(
                commit_id=commit.id,
                branch_id=branch_id,
                project_id=project.id,
                tenant_id=project.tenant_id,
                resource_kind=change.resource_kind,
                resource_id=change.resource_id,
                logical_resource_id=change.logical_resource_id,
                display_name=change.display_name,
                change_type=change.change_type,
                fingerprint=change.after_fingerprint,
                details=change.details,
            )
        )
    branch.status = "merging"
    db_session.add(branch)
    db_session.commit()
    commit_id = commit.id
    change_ids = [c.id for c in changes]
    progress = []

    def checkpoint():
        if cancel and progress:
            raise RuntimeError("cancel after batch")

    reads = []

    def capture(_conn, _cursor, statement, _params, _context, _many):
        if statement.startswith("SELECT entities."):
            reads.append(statement)

    engine = db_session.get_bind()
    event.listen(engine, "before_cursor_execute", capture)
    db_session.info["allow_project_branch_promotion"] = True
    try:
        with selected_branch_scope(branch_id):
            if cancel:
                with pytest.raises(RuntimeError, match="cancel after batch"):
                    rebase_selected_changes(
                        db_session,
                        branch=branch,
                        expected_commit_id=commit_id,
                        change_ids=change_ids,
                        resolutions={},
                        actor_id=None,
                        checkpoint=checkpoint,
                        progress=lambda *p: progress.append(p),
                    )
                db_session.rollback()
            else:
                report = rebase_selected_changes(
                    db_session,
                    branch=branch,
                    expected_commit_id=commit_id,
                    change_ids=change_ids,
                    resolutions={},
                    actor_id=None,
                    checkpoint=checkpoint,
                    progress=lambda *p: progress.append(p),
                )
                assert report["prepared_count"] == 3
                assert all(r["rebased"] for r in report["resources"])
                db_session.commit()
    finally:
        db_session.info.pop("allow_project_branch_promotion", None)
        event.remove(engine, "before_cursor_execute", capture)
    assert len(reads) == 2
    assert progress == [("rebasing", 3)]
    db_session.expire_all()
    with selected_branch_scope(branch_id):
        for index, resource_id in enumerate(ids):
            row = db_session.get(Entity, resource_id)
            assert row is not None
            assert row.canonical_name == f"{'Original' if cancel else 'Updated'} {index}"
    assert db_session.get(ProjectBranchCommit, commit_id).tree_fingerprint == "a" * 64
    assert (
        len(
            list(
                db_session.exec(
                    select(ProjectBranchCommitEntry).where(
                        ProjectBranchCommitEntry.commit_id == commit_id
                    )
                )
            )
        )
        == 3
    )


def test_rebase_run_fence_retry_and_terminal_release(db_session: Session, project: Project):
    from backend.core.runtime import RunLeaseLost
    from backend.modules.project_branches.branch_commit_bulk import commit_staged_changes
    from backend.modules.project_branches.branch_runs import enqueue_branch_run
    from backend.modules.project_branches.merge import (
        claim_branch_run,
        complete_branch_run,
        execute_branch_run,
    )

    branch_id, _ = _edits(db_session, project)
    branch = db_session.get(ProjectBranch, branch_id)
    assert branch is not None
    with selected_branch_scope(branch_id):
        changes = list(
            db_session.exec(
                select(ProjectBranchChange).where(ProjectBranchChange.branch_id == branch_id)
            )
        )
        for change in changes:
            change.staged = True
            change.staged_fingerprint = change.after_fingerprint
            db_session.add(change)
        db_session.commit()
        parent = commit_staged_changes(db_session, branch=branch, actor_id=None, message="Review")
        db_session.commit()
        run = enqueue_branch_run(
            db_session,
            branch=branch,
            action="rebase",
            actor_id=None,
            message="Combine edits",
            change_ids=[c.id for c in changes],
            expected_commit_id=parent.id,
        )
        db_session.commit()
        run = claim_branch_run(db_session, run_id=run.id)
        assert run is not None

        def lost_fence(_session):
            raise RunLeaseLost("test fence lost")

        with pytest.raises(RunLeaseLost, match="test fence lost"):
            execute_branch_run(db_session, run=run, commit_fence=lost_fence)
        db_session.rollback()
        assert not run.report.get("preparation_completed")
        assert all(c.after_fingerprint == c.committed_fingerprint for c in changes)
        report = execute_branch_run(db_session, run=run)
        assert report["preparation_completed"]
        assert report["prepared_count"] == 3
        assert execute_branch_run(db_session, run=run) == report
        complete_branch_run(db_session, run=run, lease_token=run.lease_token, report=report)
        assert run.status == "succeeded"
        assert branch.status == "active"


@pytest.mark.parametrize("stale", [False, True])
def test_explicit_resolution_is_pinned_to_reviewed_main(
    db_session: Session, project: Project, stale
):
    from backend.core.ontology.branch_fingerprint import (
        scoped_object_snapshot,
        snapshot_fingerprint,
    )
    from backend.modules.project_branches.rebase import _rebase_one

    branch_id, ids = _edits(db_session, project)
    branch = db_session.get(ProjectBranch, branch_id)
    change = db_session.exec(
        select(ProjectBranchChange).where(
            ProjectBranchChange.branch_id == branch_id,
            ProjectBranchChange.resource_id == ids[0],
        )
    ).one()
    main = db_session.get(Entity, change.logical_resource_id)
    assert main is not None and branch is not None
    reviewed = snapshot_fingerprint(scoped_object_snapshot(main))
    if stale:
        main.canonical_name = "Main changed after review"
        db_session.add(main)
        db_session.commit()
    with selected_branch_scope(branch_id):
        working = db_session.get(Entity, ids[0])
        assert working is not None
        working.canonical_name = "Branch choice"
        db_session.add(working)
        db_session.commit()
        outcome = _rebase_one(
            db_session,
            branch=branch,
            change=change,
            named_models=NAMED_MODELS,
            actor_id=None,
            keep="main",
            expected_main_fingerprint=reviewed,
        )
        assert outcome is not None
        assert outcome.rebased is not stale
        assert working.canonical_name == ("Branch choice" if stale else "Updated 0")
        if stale:
            assert outcome.reason == "Main changed after review; review this resolution again"
