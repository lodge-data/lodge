"""Long-running agent tools must not retain revoked human authority."""

import asyncio
import uuid

import pytest

from backend.core.agent.context import build_tool_registry
from backend.core.auth.base import AuthUser
from backend.models.documents.documents import Document

pytestmark = pytest.mark.contract


def _branch_control(db_session, session_factory, project, user, caller):
    from backend.core.agent.contracts import AgentInvocationContext
    from backend.models.communications.conversations import Conversation

    conversation = Conversation(tenant_id=project.tenant_id, project_id=project.id, user_id=user.id)
    db_session.add(conversation)
    db_session.commit()
    registry, _ = build_tool_registry(
        project.id, user.id, conversation.id, None, None, session_factory, auth_user=caller
    )
    tool = next(tool for tool in registry.all_tools if tool.name() == "control_project_branch")
    tool.set_invocation_context(
        AgentInvocationContext(
            conversation_id=conversation.id,
            model_id=None,
            tool_name=tool.name(),
            tool_call_id="permission-revocation",
            turn_index=None,
            user_id=user.id,
        )
    )
    return tool


@pytest.mark.parametrize("revocation", ["administrator", "active-user"])
def test_registered_tool_denies_revoked_principal(
    db_session, session_factory, project, normal_user, revocation
):
    normal_user.tenant_id = project.tenant_id
    normal_user.is_admin = True
    db_session.add(normal_user)
    db_session.add(
        Document(
            tenant_id=project.tenant_id,
            project_id=project.id,
            title="Revocation-protected document",
            source_path="revocation.txt",
        )
    )
    db_session.commit()
    caller = AuthUser(
        user_id=str(normal_user.id),
        email=normal_user.email,
        display_name=normal_user.display_name,
        tenant_id=project.tenant_id,
        is_admin=True,
    )
    registry, _ = build_tool_registry(
        project.id, normal_user.id, uuid.uuid4(), None, None, session_factory, auth_user=caller
    )
    tool = next(tool for tool in registry.all_tools if tool.name() == "list_documents")
    assert "Revocation-protected document" in str(asyncio.run(tool.execute({})))
    if revocation == "administrator":
        normal_user.is_admin = False
    else:
        normal_user.is_active = False
    db_session.add(normal_user)
    db_session.commit()
    result = asyncio.run(tool.execute({}))
    assert "Permission denied" in str(result)
    assert "Revocation-protected document" not in str(result)


def test_demoted_reader_cannot_use_stale_admin_for_branch_write(
    db_session, session_factory, project, normal_user
):
    from sqlmodel import select

    from backend.models.project_branches import ProjectBranch
    from backend.tests.contracts.agent.test_access_role_boundaries import _caller

    caller = _caller(
        db_session,
        project,
        normal_user,
        ["project.read", "agent.use", "agent.tool.write", "branch.read"],
    )
    normal_user.is_admin = True
    db_session.add(normal_user)
    caller.is_admin = True
    tool = _branch_control(db_session, session_factory, project, normal_user, caller)
    normal_user.is_admin = False
    db_session.add(normal_user)
    db_session.commit()
    assert asyncio.run(tool.execute({"action": "inspect"}))["ok"]
    result = asyncio.run(tool.execute({"action": "create", "name": "forbidden-after-demotion"}))
    assert "do not have permission" in str(result), result
    assert not db_session.exec(
        select(ProjectBranch).where(ProjectBranch.project_id == project.id)
    ).all()


def test_branch_write_cannot_reuse_enclosing_turn_authority(
    db_session, session_factory, project, normal_user
):
    from sqlmodel import select

    from backend.core.authz.memo import authz_memo_scope
    from backend.core.authz.resolver import resolve_project_authz
    from backend.core.middleware.tenant_context import tenant_scope
    from backend.models.access.role_definitions import RoleDefinition
    from backend.models.project_branches import ProjectBranch
    from backend.models.projects.members import ProjectMember
    from backend.tests.contracts.agent.test_access_role_boundaries import _caller

    caller = _caller(
        db_session,
        project,
        normal_user,
        ["project.read", "agent.use", "agent.tool.write", "branch.read", "branch.write"],
    )
    tool = _branch_control(db_session, session_factory, project, normal_user, caller)
    with tenant_scope(project.tenant_id), authz_memo_scope():
        assert "branch.write" in resolve_project_authz(db_session, project.id, caller).capabilities
        member = db_session.exec(
            select(ProjectMember).where(
                ProjectMember.project_id == project.id, ProjectMember.user_id == normal_user.id
            )
        ).one()
        role = db_session.get(RoleDefinition, member.role_id)
        # Direct commit represents a grant change in another request, whose
        # invalidation cannot clear this agent turn's context-local cache.
        role.capabilities = ["project.read", "agent.use", "agent.tool.write", "branch.read"]
        db_session.add(role)
        db_session.commit()
        assert asyncio.run(tool.execute({"action": "inspect"}))["ok"]
        result = asyncio.run(tool.execute({"action": "create", "name": "forbidden-cached-write"}))
        assert "do not have permission" in str(result), result
        assert not db_session.exec(
            select(ProjectBranch).where(ProjectBranch.project_id == project.id)
        ).all()
