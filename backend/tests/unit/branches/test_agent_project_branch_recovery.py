"""Agent branch deletion requires intent and exposes exact restoration."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.core.agent.project_branch_tool import ProjectBranchTool
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.access.users import User
from backend.models.base import utcnow
from backend.models.project_branches import ProjectBranch, ProjectBranchChange
from backend.models.projects.projects import Project

pytestmark = pytest.mark.unit


def _tool(session_factory, project: Project, user: User) -> ProjectBranchTool:
    return ProjectBranchTool(
        session_factory,
        project_id=project.id,
        user_id=user.id,
        auth_user=AuthUser(
            user_id=str(user.id),
            email=user.email,
            display_name=user.display_name,
            is_admin=True,
            tenant_id=project.tenant_id,
        ),
    )


def _branch_with_change(db_session: Session, project: Project) -> ProjectBranch:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"recoverable-{uuid.uuid4()}",
        created_by=project.owner_id,
    )
    db_session.add(branch)
    db_session.flush()
    resource_id = uuid.uuid4()
    db_session.add(
        ProjectBranchChange(
            tenant_id=project.tenant_id,
            project_id=project.id,
            branch_id=branch.id,
            resource_kind="app_workspace",
            resource_id=resource_id,
            logical_resource_id=resource_id,
            display_name="Finished app",
            change_type="created",
            after_fingerprint="finished-app",
        )
    )
    db_session.commit()
    return branch


@pytest.mark.asyncio
async def test_agent_cannot_delete_committed_work_without_explicit_confirmation(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    branch = _branch_with_change(db_session, project)
    dispatched: list[str] = []
    monkeypatch.setattr(
        "backend.workers.project_branches.run_project_branch_actor.send",
        dispatched.append,
    )
    tool = _tool(session_factory, project, admin_user)

    with selected_branch_scope(branch.id):
        staged = await tool.execute({"action": "set_staged", "staged": True, "all_matching": True})
        assert staged["ok"] is True
        committed = await tool.execute({"action": "commit", "message": "feat(app): finish app"})
        assert committed["ok"] is True
        refused = await tool.execute({"action": "delete"})
        accepted = await tool.execute({"action": "delete", "confirm_committed": True})

    assert refused["ok"] is False
    assert "explicitly confirm" in refused["error"]
    assert accepted["ok"] is True
    assert accepted["merge_run_id"]
    assert dispatched == [accepted["merge_run_id"]]


@pytest.mark.asyncio
async def test_agent_restores_deleted_branch_by_exact_id_from_main(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    branch = _branch_with_change(db_session, project)
    branch.status = "deleted"
    branch.archived_at = utcnow()
    db_session.add(branch)
    current = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"current-{uuid.uuid4()}",
        created_by=project.owner_id,
    )
    db_session.add(current)
    db_session.commit()
    tool = _tool(session_factory, project, admin_user)

    with selected_branch_scope(current.id):
        restored = await tool.execute({"action": "restore", "branch_id": str(branch.id)})

    assert restored["ok"] is True
    assert restored["restored"] is True
    assert restored["branch"] == {
        "id": str(branch.id),
        "name": branch.name,
        "status": "active",
    }
    db_session.refresh(branch)
    assert branch.status == "active"
    assert branch.archived_at is None
