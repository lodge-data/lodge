"""A selective revert preserves history and rolls back as one transaction."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import event, text
from sqlmodel import Session, select

from backend.core.ontology.branch_scope import project_branch_scope
from backend.core.runtime import RunLeaseLost
from backend.models.project_branches import (
    ProjectBranch,
    ProjectBranchChange,
    ProjectBranchCommit,
    ProjectBranchMergeRun,
)
from backend.models.projects.projects import Project
from backend.modules.project_branches.branch_commit_bulk import commit_staged_changes
from backend.modules.project_branches.branch_revert_bulk import revert_selected_changes
from backend.modules.project_branches.branches import enqueue_branch_run, request_branch_run_cancel
from backend.modules.project_branches.commit_delta import TreeState
from backend.modules.project_branches.commit_tree import commit_tree
from backend.modules.project_branches.merge import (
    claim_branch_run,
    complete_branch_run,
    execute_branch_run,
)

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("denied", [False, True])
@pytest.mark.parametrize("action", ["revert", "rebase"])
def test_api_recovery_requires_write_and_persists_exact_selection(
    db_session: Session, project: Project, admin_user, monkeypatch, denied, action
):
    from contextlib import contextmanager
    from unittest.mock import Mock

    from fastapi import HTTPException

    from backend.api.managed_pipelines import project_branches as api
    from backend.api.managed_pipelines.project_branch_contracts import ProjectBranchRunCreate
    from backend.core.auth.base import AuthUser

    branch, changes, parent = _seed(db_session, project, 2)
    branch.status = "active"
    db_session.add(branch)
    db_session.commit()
    user = AuthUser(
        user_id=str(admin_user.id),
        email=admin_user.email,
        display_name="Operator",
        is_admin=True,
        tenant_id=project.tenant_id,
    )

    @contextmanager
    def session_factory():
        yield db_session

    monkeypatch.setattr(api, "get_session", session_factory)
    monkeypatch.setattr(api, "verify_project_access", lambda session, pid, caller: project)
    seen = []

    def capability(session, pid, caller, name):
        seen.append((pid, caller.user_id, name))
        if denied:
            raise HTTPException(status_code=403, detail="Denied")

    monkeypatch.setattr(api, "verify_project_capability", capability)
    dispatch = Mock()
    monkeypatch.setattr(api.run_project_branch_actor, "send", dispatch)
    body = ProjectBranchRunCreate(
        action=action,
        message="Approved exclusion",
        change_ids=[changes[0].id],
        expected_commit_id=parent.id,
        resolutions={changes[0].id: {"keep": "branch", "main_fingerprint": "a" * 64}}
        if action == "rebase"
        else None,
    )
    if denied:
        with pytest.raises(HTTPException) as error:
            api.start_branch_run(branch.id, body, user)
        assert error.value.status_code == 403
        dispatch.assert_not_called()
        assert branch.status == "active"
    else:
        result = api.start_branch_run(branch.id, body, user)
        # The response withholds the report: this caller sees none of the seeded records.
        assert result.report == {}
        report = db_session.get(ProjectBranchMergeRun, result.id).report
        assert report["change_ids"] == [str(changes[0].id)]
        assert report["expected_commit_id"] == str(parent.id)
        assert result.requested_by == admin_user.id
        if action == "rebase":
            assert report["resolutions"] == {
                str(changes[0].id): {"keep": "branch", "main_fingerprint": "a" * 64}
            }
        dispatch.assert_called_once_with(str(result.id))
    assert seen == [(project.id, user.user_id, "branch.write")]


def test_queued_revert_cancellation_leaves_history_and_selection_intact(
    db_session: Session, project: Project
):
    branch, changes, parent = _seed(db_session, project, 2)
    with project_branch_scope(branch.id):
        branch.status = "active"
        db_session.add(branch)
        db_session.commit()
        run = enqueue_branch_run(
            db_session,
            branch=branch,
            action="revert",
            actor_id=None,
            message="Cancelled exclusion",
            change_ids=[changes[0].id],
            expected_commit_id=parent.id,
        )
        db_session.commit()
        request_branch_run_cancel(db_session, run=run)
        db_session.commit()
        assert run.status == "cancelled"
        assert branch.status == "active"
        assert changes[0].committed_fingerprint == "value-0"
        assert claim_branch_run(db_session, run_id=run.id) is None
        assert (
            len(
                db_session.exec(
                    select(ProjectBranchCommit).where(ProjectBranchCommit.branch_id == branch.id)
                ).all()
            )
            == 1
        )


def test_inline_revert_reads_and_writes_only_the_reverted_resource(
    db_session: Session, project: Project, monkeypatch
):
    from backend.modules.project_branches import branches

    branch, changes, parent = _seed(db_session, project, 1001)
    branch.status = "active"
    with project_branch_scope(branch.id):
        db_session.add(branch)
        db_session.flush()

        def forbidden(*_args, **_kwargs):
            pytest.fail("inline revert must not hydrate the commit tree")

        monkeypatch.setattr(branches, "list_commit_entries", forbidden)
        result = branches.revert_committed_changes(
            db_session,
            branch=branch,
            actor_id=None,
            message="Excluded",
            changes=[changes[0]],
        )
    successor = result["commit"]
    assert result["promotes"] == 1000 == successor.entry_count
    assert successor.parent_commit_id == parent.id
    assert _written(db_session, successor) == 0
    assert _superseded(db_session, successor) == 1
    assert (changes[0].resource_kind, changes[0].resource_id) not in _tree(db_session, successor)
    assert successor.tree_fingerprint == _hash(_tree(db_session, successor))


def test_inline_revert_rejects_large_snapshot_head(db_session: Session, project: Project):
    from backend.modules.project_branches import branches

    branch = ProjectBranch(
        tenant_id=project.tenant_id, project_id=project.id, name=str(uuid.uuid4())
    )
    db_session.add(branch)
    db_session.flush()
    head = ProjectBranchCommit(
        tenant_id=project.tenant_id,
        project_id=project.id,
        branch_id=branch.id,
        message="Snapshot",
        tree_fingerprint="a" * 64,
        seq=1,
    )
    db_session.add(head)
    db_session.flush()
    db_session.execute(
        text("""
        INSERT INTO project_branch_commit_entries
          (id,tenant_id,project_id,branch_id,commit_id,resource_kind,resource_id,
           logical_resource_id,display_name,change_type,fingerprint,details,created_at,updated_at)
        SELECT gen_random_uuid(),:tenant,:project,:branch,:commit,'entity',id,id,
               'Entity ' || n,'created',repeat('a',64),'{}',now(),now()
        FROM (SELECT gen_random_uuid() AS id,n FROM generate_series(1,1001) n) identities
    """),
        {
            "tenant": project.tenant_id,
            "project": project.id,
            "branch": branch.id,
            "commit": head.id,
        },
    )
    with pytest.raises(ValueError, match="background revert"):
        branches.revert_committed_changes(
            db_session, branch=branch, actor_id=None, message="Excluded", changes=[]
        )


def _tree(session: Session, commit: ProjectBranchCommit) -> dict:
    return {
        (kind, resource): (fingerprint, details)
        for kind, resource, fingerprint, details in commit_tree(
            session,
            commit,
            columns=("resource_kind", "resource_id", "fingerprint", "details"),
        )
    }


def _hash(tree: dict) -> str:
    state = TreeState()
    state.add((kind, resource, fingerprint) for (kind, resource), (fingerprint, _) in tree.items())
    return state.fingerprint


def _written(session: Session, commit: ProjectBranchCommit) -> int:
    return session.execute(
        text("SELECT count(*) FROM project_branch_commit_entries WHERE commit_id = :id"),
        {"id": commit.id},
    ).scalar_one()


def _superseded(session: Session, commit: ProjectBranchCommit) -> int:
    return session.execute(
        text(
            "SELECT count(*) FROM project_branch_commit_entries "
            "WHERE branch_id = :branch AND superseded_seq = :seq"
        ),
        {"branch": commit.branch_id, "seq": commit.seq},
    ).scalar_one()


@pytest.mark.parametrize("lose_fence", [False, True])
@pytest.mark.parametrize("previous_work", [0, 10_000_000])
def test_worker_revert_fences_atomic_result_and_does_not_repeat(
    db_session: Session, project: Project, lose_fence: bool, previous_work: int
):
    branch, changes, parent = _seed(db_session, project, 1105)
    with project_branch_scope(branch.id):
        branch.status = "active"
        db_session.add(branch)
        db_session.commit()
        args = dict(
            branch=branch,
            action="revert",
            actor_id=None,
            message="Audited exclusion",
            change_ids=[changes[0].id],
            expected_commit_id=parent.id,
        )
        run = enqueue_branch_run(db_session, **args)
        db_session.commit()
        assert enqueue_branch_run(db_session, **args).id == run.id
        with pytest.raises(ValueError, match="different revert selection"):
            enqueue_branch_run(db_session, **{**args, "change_ids": [changes[1].id]})
        db_session.rollback()
        run = claim_branch_run(db_session, run_id=run.id)
        assert run is not None
        run.work_units_done = previous_work
        db_session.add(run)
        db_session.commit()
        progress = []

        def fence(_session):
            raise RunLeaseLost("simulated final fence loss")

        if lose_fence:
            with pytest.raises(RunLeaseLost, match="final fence loss"):
                execute_branch_run(db_session, run=run, commit_fence=fence)
            db_session.rollback()
            assert not run.report.get("preparation_completed")
            assert (
                len(
                    db_session.exec(
                        select(ProjectBranchCommit).where(
                            ProjectBranchCommit.branch_id == branch.id
                        )
                    ).all()
                )
                == 1
            )
            assert changes[0].committed_fingerprint == "value-0"
        report = execute_branch_run(
            db_session, run=run, publish_progress=lambda *values: progress.append(values)
        )
        assert report["preparation_completed"] is True
        assert report["expected_commit_id"] == str(parent.id)
        assert report["change_ids"] == [str(changes[0].id)]
        assert report["promotes"] == 1104
        assert report["reverted"][0]["fingerprint"] == "value-0"
        assert execute_branch_run(db_session, run=run) == report
        complete_branch_run(db_session, run=run, lease_token=run.lease_token, report=report)
        assert run.status == "succeeded"
        assert branch.status == "active"
        assert progress
        assert all(records == previous_work + completed for _, completed, _, records in progress)
        assert progress[0][3] > previous_work
        assert (
            len(
                db_session.exec(
                    select(ProjectBranchCommit).where(ProjectBranchCommit.branch_id == branch.id)
                ).all()
            )
            == 2
        )


def _seed(session: Session, project: Project, count: int, *, mixed: bool = False):
    branch = ProjectBranch(
        tenant_id=project.tenant_id, project_id=project.id, name=str(uuid.uuid4())
    )
    session.add(branch)
    session.flush()
    changes = []
    with project_branch_scope(branch.id):
        for index in range(count):
            resource_id = uuid.uuid4()
            change = ProjectBranchChange(
                tenant_id=project.tenant_id,
                project_id=project.id,
                branch_id=branch.id,
                resource_kind="relationship" if mixed and index % 2 else "entity",
                resource_id=resource_id,
                logical_resource_id=resource_id,
                display_name=f"Record {index}",
                after_fingerprint=f"value-{index}",
                staged_fingerprint=f"value-{index}",
                staged=True,
                details={"evidence": [index]},
            )
            changes.append(change)
            session.add(change)
        session.flush()
        parent = commit_staged_changes(session, branch=branch, actor_id=None, message="Original")
        branch.status = "merging"
        session.add(branch)
        session.commit()
    return branch, changes, parent


@pytest.mark.parametrize("cancel", [False, True])
@pytest.mark.parametrize("excluded_count", [2, 1000, 2105])
def test_batched_successor_is_atomic_and_preserves_parent(
    db_session: Session, project: Project, cancel, excluded_count
):
    branch, changes, parent = _seed(db_session, project, 2105, mixed=True)
    parent_id, parent_hash = parent.id, parent.tree_fingerprint
    ordered = sorted(changes, key=lambda change: (change.resource_kind, change.resource_id))
    excluded = [changes[0], changes[-1]] if excluded_count == 2 else ordered[:excluded_count]
    selected = [change.id for change in excluded]
    excluded_resources = {change.resource_id for change in excluded}
    original = {
        (c.resource_kind, c.resource_id): (c.committed_fingerprint, c.details) for c in changes
    }
    progress = []
    inserts = []
    supersedes = []

    def capture(_connection, _cursor, statement, _parameters, _context, _many):
        if "INSERT INTO project_branch_commit_entries" in statement:
            inserts.append(statement)
        if statement.startswith("UPDATE project_branch_commit_entries SET"):
            supersedes.append(statement)

    def checkpoint():
        if cancel and any(stage == "copying_commit" for stage, _ in progress):
            raise RuntimeError("cancel during tree copy")

    def execute():
        return revert_selected_changes(
            db_session,
            branch=branch,
            expected_commit_id=parent_id,
            change_ids=selected,
            actor_id=None,
            message="Exclude selected unavailable records; retain source",
            checkpoint=checkpoint,
            progress=lambda *values: progress.append(values),
        )

    engine = db_session.get_bind()
    event.listen(engine, "before_cursor_execute", capture)
    try:
        with project_branch_scope(branch.id):
            if cancel:
                with pytest.raises(RuntimeError, match="cancel during tree copy"):
                    execute()
                db_session.rollback()
                assert (
                    len(
                        db_session.exec(
                            select(ProjectBranchCommit).where(
                                ProjectBranchCommit.branch_id == branch.id
                            )
                        ).all()
                    )
                    == 1
                )
                assert all(c.committed_fingerprint is not None for c in changes)
                cancel = False
                progress.clear()
                inserts.clear()
                supersedes.clear()
            report = execute()
            db_session.commit()
            assert report["promotes"] == 2105 - excluded_count
            assert {row["change_id"] for row in report["reverted"]} == set(map(str, selected))
            successor = db_session.get(ProjectBranchCommit, uuid.UUID(report["commit_id"]))
            assert successor.parent_commit_id == parent_id
            assert parent.tree_fingerprint == parent_hash
            assert _tree(db_session, parent) == original
            kept = _tree(db_session, successor)
            assert kept == {
                key: value for key, value in original.items() if key[1] not in excluded_resources
            }
            assert successor.tree_fingerprint == _hash(kept)
            assert successor.entry_count == len(kept)
            # O(selection): nothing is copied, one bounded UPDATE per thousand exclusions.
            assert inserts == []
            assert len(supersedes) == {2: 1, 1000: 1, 2105: 3}[excluded_count]
            assert _written(db_session, successor) == 0
            assert _superseded(db_session, successor) == excluded_count
            assert [done for _, done in progress] == sorted(done for _, done in progress)
            for change in changes:
                assert change.committed_fingerprint == (
                    None if change.id in selected else change.after_fingerprint
                )
            assert changes[0].after_fingerprint == "value-0"
            assert changes[0].details == {"evidence": [0]}
    finally:
        event.remove(engine, "before_cursor_execute", capture)


@pytest.mark.parametrize("invalid", ["foreign", "staged", "modified", "head", "duplicate"])
def test_refuses_changed_or_foreign_selection(db_session: Session, project: Project, invalid):
    branch, changes, parent = _seed(db_session, project, 2)
    _, foreign, _ = _seed(db_session, project, 1)
    selected = [changes[0].id]
    head = parent.id
    if invalid == "foreign":
        selected = [foreign[0].id]
    elif invalid == "staged":
        changes[0].staged = True
    elif invalid == "modified":
        changes[0].after_fingerprint = "newer"
    elif invalid == "head":
        head = uuid.uuid4()
    else:
        selected *= 2
    with project_branch_scope(branch.id):
        db_session.flush()
        with pytest.raises(ValueError):
            revert_selected_changes(
                db_session,
                branch=branch,
                expected_commit_id=head,
                change_ids=selected,
                actor_id=None,
                message="Audit",
                checkpoint=lambda: None,
                progress=lambda *_: None,
            )
        assert (
            len(
                db_session.exec(
                    select(ProjectBranchCommit).where(ProjectBranchCommit.branch_id == branch.id)
                ).all()
            )
            == 1
        )
