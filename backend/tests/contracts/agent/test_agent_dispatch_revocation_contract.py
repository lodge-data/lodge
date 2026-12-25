"""Tool delegation can be revoked independently of access to its underlying data."""

import asyncio
import uuid

from sqlmodel import select

from backend.core.agent.context import build_tool_registry
from backend.models.access.role_definitions import RoleDefinition
from backend.models.documents.documents import Document
from backend.tests.contracts.agent.test_access_role_boundaries import _caller


def test_registered_document_read_denies_after_tool_grant_revocation(
    db_session, session_factory, project, normal_user
):
    data_permissions = ["project.read", "agent.use", "asset.read.metadata", "asset.read.content"]
    caller = _caller(db_session, project, normal_user, [*data_permissions, "agent.tool.read"])
    db_session.add(
        Document(
            tenant_id=project.tenant_id,
            project_id=project.id,
            title="Delegation-protected document",
            source_path="delegation.txt",
        )
    )
    db_session.commit()
    registry, _ = build_tool_registry(
        project.id, normal_user.id, uuid.uuid4(), None, None, session_factory, auth_user=caller
    )
    tool = next(tool for tool in registry.all_tools if tool.name() == "list_documents")
    assert "Delegation-protected document" in str(asyncio.run(tool.execute({})))
    role = db_session.exec(
        select(RoleDefinition).where(
            RoleDefinition.project_id == project.id, RoleDefinition.name == "Audit probe"
        )
    ).one()
    role.capabilities = data_permissions
    db_session.add(role)
    db_session.commit()
    result = asyncio.run(tool.execute({}))
    assert "Permission denied" in str(result), result
    assert "Delegation-protected document" not in str(result), result
