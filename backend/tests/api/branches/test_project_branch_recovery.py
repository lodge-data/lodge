"""Branch deletion preserves customer work and supports exact restoration."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.access.users import User
from backend.models.assets.versions import AssetVersion
from backend.models.events.domain_events import DomainEvent
from backend.models.project_branches import ProjectBranch, ProjectBranchChange, ProjectBranchCommit
from backend.models.projects.projects import Project
from backend.models.workspaces.app import AppWorkspace
from backend.models.workspaces.snapshots import WorkspaceSnapshot
from backend.modules.app_workspaces.service import create_app_workspace, update_app_workspace
from backend.modules.project_branches.branches import commit_staged_changes, stage_changes
from backend.modules.project_branches.merge import (
    claim_branch_run,
    complete_branch_run,
    execute_branch_run,
)
from backend.modules.project_branches.service import create_project_branch

pytestmark = pytest.mark.integration


def test_committed_app_branch_delete_is_confirmed_preserved_and_restorable(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dispatched: list[str] = []
    monkeypatch.setattr(
        "backend.api.managed_pipelines.project_branches.run_project_branch_actor.send",
        dispatched.append,
    )
    created = admin_client.post(
        "/api/admin/pipelines/branches",
        json={"project_id": str(project.id), "name": "Finished app"},
    )
    assert created.status_code == 201, created.text
    branch_id = uuid.UUID(created.json()["id"])

    with project_branch_scope(branch_id):
        workspace = create_app_workspace(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            actor_id=admin_user.id,
            name="Coach Atlas",
        )
        db_session.flush()
        source = dict(workspace.source_files)
        source["src/App.tsx"] = "export default function App(){return <main>Good</main>}\n"
        workspace = update_app_workspace(
            db_session,
            workspace=workspace,
            actor_id=admin_user.id,
            expected_revision=workspace.revision,
            source_files=source,
            tool_name="pytest.finished_app",
        )
        second_source = dict(workspace.source_files)
        second_source["src/stats.ts"] = "export const missingStats = [];\n"
        workspace = update_app_workspace(
            db_session,
            workspace=workspace,
            actor_id=admin_user.id,
            expected_revision=workspace.revision,
            source_files=second_source,
            tool_name="pytest.finished_app",
        )
        snapshot = WorkspaceSnapshot(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch_id,
            workspace_kind="app",
            workspace_id=workspace.id,
            state={"revision": workspace.revision, "source_files": second_source},
            created_by=admin_user.id,
        )
        db_session.add(snapshot)
        change = db_session.exec(
            select(ProjectBranchChange).where(
                ProjectBranchChange.branch_id == branch_id,
                ProjectBranchChange.resource_kind == "app_workspace",
            )
        ).one()
        stage_changes(
            db_session,
            branch=db_session.get(ProjectBranch, branch_id),
            changes=[change],
            staged=True,
            actor_id=admin_user.id,
        )
        commit = commit_staged_changes(
            db_session,
            branch=db_session.get(ProjectBranch, branch_id),
            actor_id=admin_user.id,
            message="feat(app): finish coach atlas",
        )
        db_session.commit()
        workspace_id = workspace.id
        snapshot_id = snapshot.id
        commit_id = commit.id

    refused = admin_client.post(
        f"/api/admin/pipelines/branches/{branch_id}/merge-runs",
        json={"action": "delete"},
    )
    assert refused.status_code == 409, refused.text
    assert "explicitly confirm" in refused.text

    started = admin_client.post(
        f"/api/admin/pipelines/branches/{branch_id}/merge-runs",
        json={"action": "delete", "confirm_committed": True},
    )
    assert started.status_code == 202, started.text
    run_id = uuid.UUID(started.json()["id"])
    assert dispatched == [str(run_id)]

    run = claim_branch_run(db_session, run_id=run_id)
    assert run is not None and run.lease_token is not None
    report = execute_branch_run(db_session, run=run)
    complete_branch_run(
        db_session,
        run=run,
        lease_token=run.lease_token,
        report=report,
    )
    assert report["recoverable"] is True

    default_list = admin_client.get(
        "/api/admin/pipelines/branches", params={"project_id": str(project.id)}
    )
    deleted_list = admin_client.get(
        "/api/admin/pipelines/branches",
        params={"project_id": str(project.id), "include_deleted": "true"},
    )
    assert all(row["id"] != str(branch_id) for row in default_list.json())
    archived = next(row for row in deleted_list.json() if row["id"] == str(branch_id))
    assert archived["status"] == "deleted"
    assert archived["archived_at"] is not None

    _assert_app_history_exists(
        db_session,
        branch_id=branch_id,
        workspace_id=workspace_id,
        snapshot_id=snapshot_id,
        commit_id=commit_id,
    )

    restored = admin_client.post(f"/api/admin/pipelines/branches/{branch_id}/restore")
    assert restored.status_code == 200, restored.text
    assert restored.json()["status"] == "active"
    assert restored.json()["archived_at"] is None
    _assert_app_history_exists(
        db_session,
        branch_id=branch_id,
        workspace_id=workspace_id,
        snapshot_id=snapshot_id,
        commit_id=commit_id,
    )

    events = db_session.exec(
        select(DomainEvent)
        .where(
            DomainEvent.project_id == project.id,
            col(DomainEvent.verb).in_(("project.branch.deleted", "project.branch.restored")),
        )
        .execution_options(include_all_project_branches=True)
    ).all()
    assert [event.verb for event in events] == [
        "project.branch.deleted",
        "project.branch.restored",
    ]
    assert all(event.actor_id == admin_user.id for event in events)


def test_restore_rejects_an_active_branch_with_the_same_name(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    deleted = create_project_branch(
        db_session,
        project=project,
        name="Collision",
        actor_id=admin_user.id,
    )
    deleted.status = "deleted"
    deleted.archived_at = deleted.updated_at
    db_session.add(deleted)
    db_session.flush()
    active = create_project_branch(
        db_session,
        project=project,
        name="Collision",
        actor_id=admin_user.id,
    )
    db_session.commit()

    response = admin_client.post(f"/api/admin/pipelines/branches/{deleted.id}/restore")

    assert response.status_code == 409, response.text
    db_session.refresh(deleted)
    db_session.refresh(active)
    assert deleted.status == "deleted"
    assert deleted.archived_at is not None
    assert active.status == "active"
    assert active.archived_at is None


def _assert_app_history_exists(
    session: Session,
    *,
    branch_id: uuid.UUID,
    workspace_id: uuid.UUID,
    snapshot_id: uuid.UUID,
    commit_id: uuid.UUID,
) -> None:
    options = {"include_all_project_branches": True}
    workspace = session.exec(
        select(AppWorkspace)
        .where(AppWorkspace.id == workspace_id, AppWorkspace.project_branch_id == branch_id)
        .execution_options(**options)
    ).one()
    assert workspace.revision == 3
    assert workspace.source_files["src/stats.ts"] == "export const missingStats = [];\n"
    versions = session.exec(
        select(AssetVersion)
        .where(
            AssetVersion.asset_id == workspace_id,
            AssetVersion.project_branch_id == branch_id,
        )
        .execution_options(**options)
    ).all()
    assert [version.version_number for version in versions] == [1, 2]
    assert (
        session.exec(
            select(WorkspaceSnapshot)
            .where(WorkspaceSnapshot.id == snapshot_id)
            .execution_options(**options)
        )
        .one()
        .project_branch_id
        == branch_id
    )
    assert (
        session.exec(
            select(ProjectBranchCommit)
            .where(ProjectBranchCommit.id == commit_id)
            .execution_options(**options)
        )
        .one()
        .branch_id
        == branch_id
    )
