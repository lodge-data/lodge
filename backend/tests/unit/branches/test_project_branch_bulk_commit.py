from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import event, func, text
from sqlmodel import Session, col, select

from backend.core.db.owner_operations import analyze_table
from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.project_branches import (
    ProjectBranch,
    ProjectBranchChange,
    ProjectBranchCommit,
    ProjectBranchCommitEntry,
)
from backend.models.projects.projects import Project
from backend.modules.project_branches.branch_change_serialization import content_fingerprint
from backend.modules.project_branches.branches import (
    commit_staged_changes,
    record_branch_change,
    set_change_staged,
)
from backend.modules.project_branches.commit_delta import TreeState
from backend.modules.project_branches.commit_tree import commit_tree


def _branch(session: Session, project: Project) -> ProjectBranch:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Bulk commit branch",
        clock_at=datetime.now(timezone.utc),
        status="active",
    )
    session.add(branch)
    session.flush()
    return branch


def _stage_change(
    session: Session,
    *,
    branch: ProjectBranch,
    resource_id: uuid.UUID,
    display_name: str,
    value: int,
) -> tuple[str, uuid.UUID, str]:
    with project_branch_scope(branch.id):
        change = record_branch_change(
            session,
            project_id=branch.project_id,
            tenant_id=branch.tenant_id,
            resource_kind="entity",
            resource_id=resource_id,
            display_name=display_name,
            details={"value": value},
        )
    assert change is not None
    set_change_staged(
        session,
        branch=branch,
        change_id=change.id,
        staged=True,
        actor_id=None,
    )
    assert change.staged_fingerprint is not None
    return change.resource_kind, change.resource_id, change.staged_fingerprint


def _fingerprint(entries: list[tuple[str, uuid.UUID, str]]) -> str:
    state = TreeState()
    state.add(entries)
    return state.fingerprint


def _tree(session: Session, commit: ProjectBranchCommit) -> list[tuple[str, uuid.UUID, str]]:
    return commit_tree(session, commit, columns=("resource_kind", "resource_id", "fingerprint"))


def _rows_written(session: Session, commit: ProjectBranchCommit) -> int:
    return session.exec(
        select(func.count())
        .select_from(ProjectBranchCommitEntry)
        .where(ProjectBranchCommitEntry.commit_id == commit.id)
    ).one()


def test_commit_staged_changes_streams_and_bulk_writes_the_tree(
    db_session: Session,
    project: Project,
) -> None:
    branch = _branch(db_session, project)
    entries = [
        _stage_change(
            db_session,
            branch=branch,
            resource_id=uuid.uuid4(),
            display_name=f"Player {index}",
            value=index,
        )
        for index in range(250)
    ]
    db_session.expunge_all()
    branch = db_session.get(ProjectBranch, branch.id)
    assert branch is not None
    hydrated_ledger_rows: list[object] = []

    def capture_load(_session: Session, instance: object) -> None:
        if isinstance(instance, (ProjectBranchChange, ProjectBranchCommitEntry)):
            hydrated_ledger_rows.append(instance)

    event.listen(db_session, "loaded_as_persistent", capture_load)
    try:
        commit = commit_staged_changes(
            db_session,
            branch=branch,
            actor_id=None,
            message="Commit projected players",
        )
    finally:
        event.remove(db_session, "loaded_as_persistent", capture_load)

    assert hydrated_ledger_rows == []
    assert (commit.seq, commit.format, commit.entry_count) == (1, 2, 250)
    assert commit.tree_fingerprint == _fingerprint(entries)
    assert sorted(_tree(db_session, commit)) == sorted(entries)
    assert (
        db_session.exec(
            select(func.count())
            .select_from(ProjectBranchChange)
            .where(
                ProjectBranchChange.branch_id == branch.id,
                col(ProjectBranchChange.staged).is_(True),
            )
        ).one()
        == 0
    )


def test_bulk_commit_preserves_parent_tree_and_replaces_one_entry(
    db_session: Session,
    project: Project,
) -> None:
    branch = _branch(db_session, project)
    first_id = uuid.uuid4()
    inherited_id = uuid.uuid4()
    first_entries = [
        _stage_change(
            db_session, branch=branch, resource_id=first_id, display_name="First version", value=1
        ),
        _stage_change(
            db_session, branch=branch, resource_id=inherited_id, display_name="Inherited", value=2
        ),
    ]
    parent = commit_staged_changes(db_session, branch=branch, actor_id=None, message="Initial")

    replacement = _stage_change(
        db_session, branch=branch, resource_id=first_id, display_name="Second version", value=3
    )
    new_entry = _stage_change(
        db_session, branch=branch, resource_id=uuid.uuid4(), display_name="New entry", value=4
    )
    commit = commit_staged_changes(
        db_session, branch=branch, actor_id=None, message="Replace and append"
    )

    expected = [first_entries[1], replacement, new_entry]
    assert commit.parent_commit_id == parent.id and commit.seq == parent.seq + 1
    assert commit.tree_fingerprint == _fingerprint(expected)
    assert _rows_written(db_session, commit) == 2
    assert sorted((e.resource_id, e.display_name) for e in commit_tree(db_session, commit)) == (
        sorted(
            [(inherited_id, "Inherited"), (new_entry[1], "New entry"), (first_id, "Second version")]
        )
    )
    # The parent's tree is unchanged by its successor.
    assert sorted(_tree(db_session, parent)) == sorted(first_entries)
    assert parent.tree_fingerprint == _fingerprint(first_entries)


def _stage_rows(session: Session, project: Project, branch: ProjectBranch, count: int) -> list:
    entries = []
    with project_branch_scope(branch.id):
        for index in range(count):
            kind = "entity" if index < 1100 else "relationship"
            resource_id = uuid.UUID(int=index + 1)
            fingerprint = content_fingerprint({"value": index})
            entries.append((kind, resource_id, fingerprint))
            session.add(
                ProjectBranchChange(
                    tenant_id=project.tenant_id,
                    project_id=project.id,
                    branch_id=branch.id,
                    resource_kind=kind,
                    resource_id=resource_id,
                    logical_resource_id=resource_id,
                    change_type="created",
                    display_name=f"Resource {index}",
                    after_fingerprint=fingerprint,
                    staged=True,
                    staged_fingerprint=fingerprint,
                    details={"value": index},
                )
            )
        session.flush()
    return entries


def test_commit_is_bounded_cancellable_and_atomic(db_session: Session, project: Project):
    branch = _branch(db_session, project)
    entries = _stage_rows(db_session, project, branch, 2105)
    progress = []

    def publish(stage, done):
        progress.append((stage, done))

    def checkpoint():
        if any(stage == "copying_commit" for stage, _ in progress):
            raise RuntimeError("cancelled between copy batches")

    insert_sizes = []

    def capture_insert(_connection, cursor, statement, _parameters, _context, _many):
        if statement.startswith("INSERT INTO project_branch_commit_entries"):
            insert_sizes.append(cursor.rowcount)

    bind = db_session.get_bind()
    savepoint = db_session.begin_nested()
    event.listen(bind, "after_cursor_execute", capture_insert)
    try:
        with pytest.raises(RuntimeError, match="cancelled between copy batches"):
            commit_staged_changes(
                db_session,
                branch=branch,
                actor_id=None,
                message="Cancelled copy",
                checkpoint=checkpoint,
                progress=publish,
            )
    finally:
        event.remove(bind, "after_cursor_execute", capture_insert)
    savepoint.rollback()
    assert insert_sizes == [1000]
    assert not db_session.exec(
        select(ProjectBranchCommit).where(ProjectBranchCommit.branch_id == branch.id)
    ).all()
    assert (
        db_session.exec(
            select(func.count())
            .select_from(ProjectBranchChange)
            .where(
                ProjectBranchChange.branch_id == branch.id,
                col(ProjectBranchChange.staged).is_(True),
            )
        ).one()
        == 2105
    )
    assert [done for stage, done in progress if stage == "copying_commit"] == [1000]
    progress.clear()
    result = commit_staged_changes(
        db_session, branch=branch, actor_id=None, message="Retried copy", progress=publish
    )
    assert result.tree_fingerprint == _fingerprint(entries)
    assert [done for stage, done in progress if stage == "copying_commit"] == [1000, 2000, 2105]
    assert [done for stage, done in progress if stage == "recording_commit"] == [
        3105,
        4105,
        4210,
    ]
    assert [done for _, done in progress] == sorted(done for _, done in progress)
    assert _rows_written(db_session, result) == 2105


def test_commit_copy_count_mismatch_rolls_back(db_session: Session, project: Project, monkeypatch):
    from backend.modules.project_branches import branch_commit_bulk as bulk

    branch = _branch(db_session, project)
    _stage_change(
        db_session, branch=branch, resource_id=uuid.uuid4(), display_name="Staged", value=1
    )
    insert = bulk.insert_entries

    def lose_a_row(*args, **kwargs):
        return insert(*args, **kwargs)[1:]

    monkeypatch.setattr(bulk, "insert_entries", lose_a_row)
    savepoint = db_session.begin_nested()
    with pytest.raises(ValueError, match="commit tree changed during copy"):
        bulk.commit_staged_changes(db_session, branch=branch, actor_id=None, message="Mismatch")
    savepoint.rollback()
    assert not db_session.exec(
        select(ProjectBranchCommit).where(ProjectBranchCommit.branch_id == branch.id)
    ).all()
    assert (
        db_session.exec(
            select(ProjectBranchChange.staged).where(ProjectBranchChange.branch_id == branch.id)
        ).one()
        is True
    )


def test_commit_batch_seeks_staged_rows_without_walking_the_ledger(
    db_session: Session, project: Project
) -> None:
    """A few staged edits on a huge ledger must not cost O(ledger) per batch."""

    branch = _branch(db_session, project)
    other = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Other staged branch",
        clock_at=datetime.now(timezone.utc),
        status="active",
    )
    db_session.add(other)
    db_session.flush()
    # Production shape: a huge unstaged ledger here and many staged rows on
    # another branch, so estimates favour walking the unique key index.
    for target, staged in ((branch, False), (other, True)):
        db_session.exec(
            text(
                """
                INSERT INTO project_branch_changes
                    (id, created_at, updated_at, tenant_id, project_id, branch_id,
                     resource_kind, resource_id, logical_resource_id, display_name,
                     change_type, staged, details)
                SELECT gen_random_uuid(), now(), now(), :tenant, :project, :branch,
                       'relationship', created.id, created.id, 'ledger',
                       'created', :staged, '{}'::jsonb
                  FROM (SELECT gen_random_uuid() AS id FROM generate_series(1, 20000)) created
                """
            ).bindparams(
                tenant=target.tenant_id, project=target.project_id, branch=target.id, staged=staged
            )
        )
    for index in range(2):
        _stage_change(
            db_session,
            branch=branch,
            resource_id=uuid.uuid4(),
            display_name=f"Staged {index}",
            value=index,
        )
    analyze_table(db_session, "project_branch_changes")
    seeks = []

    def capture(_connection, cursor, statement, parameters, _context, _many):
        if statement.startswith(
            "SELECT project_branch_changes.resource_kind, project_branch_changes.resource_id"
        ):
            seeks.append(cursor.mogrify(statement, parameters).decode())

    bind = db_session.get_bind()
    event.listen(bind, "before_cursor_execute", capture)
    try:
        commit_staged_changes(db_session, branch=branch, actor_id=None, message="Two edits")
    finally:
        event.remove(bind, "before_cursor_execute", capture)
    # The existence probe, then a populated and a terminating seek for the copy
    # and again for recording the commit on the ledger.
    assert len(seeks) == 5
    for seek in seeks:
        plan = "\n".join(db_session.connection().exec_driver_sql(f"EXPLAIN {seek}").scalars())
        assert "ix_project_branch_changes_staged_resource" in plan, plan
