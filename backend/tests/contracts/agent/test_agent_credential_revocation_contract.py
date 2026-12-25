"""An existing tool registry cannot outlive the credential that admitted it."""

import asyncio
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from backend.core.agent.context import build_tool_registry
from backend.core.auth.base import AuthUser
from backend.models.access.api_keys import ApiKey
from backend.models.documents.documents import Document

pytestmark = pytest.mark.contract


@pytest.mark.parametrize(
    "change",
    [
        "revoke",
        "expire",
        "rotate",
        "delete",
        "freeze",
        "projects",
        "scopes",
        "owner-tenant",
        "malformed-project",
        "valid",
        "expanded",
        "legacy-key",
        "allowlist-expand",
    ],
)
def test_registered_tool_rechecks_key(db_session, session_factory, project, normal_user, change):
    normal_user.tenant_id = project.tenant_id
    normal_user.is_admin = True
    db_session.add(normal_user)
    if change == "allowlist-expand":
        project.owner_id = normal_user.id
        db_session.add(project)
    key = ApiKey(
        tenant_id=None if change == "legacy-key" else project.tenant_id,
        user_id=normal_user.id,
        created_by=normal_user.id,
        name="Agent credential",
        key_hash=uuid.uuid4().hex * 2,
        key_prefix="exk_test",
        scopes=["read:documents"],
        project_ids=[str(project.id)] if change == "allowlist-expand" else None,
    )
    db_session.add(key)
    db_session.add(
        Document(
            tenant_id=project.tenant_id,
            project_id=project.id,
            title="Credential-protected document",
            source_path="credential.txt",
        )
    )
    db_session.commit()
    caller = AuthUser(
        user_id=str(normal_user.id),
        email=normal_user.email,
        display_name=normal_user.display_name,
        tenant_id=project.tenant_id,
        is_admin=change != "allowlist-expand",
        granted_project_ids=[project.id] if change == "allowlist-expand" else None,
        api_key_id=key.id,
        granted_scopes=list(key.scopes),
    )
    registry, _ = build_tool_registry(
        project.id, normal_user.id, uuid.uuid4(), None, None, session_factory, auth_user=caller
    )
    tool = next(tool for tool in registry.all_tools if tool.name() == "list_documents")
    assert "Credential-protected document" in str(asyncio.run(tool.execute({})))
    past = datetime.now(timezone.utc) - timedelta(seconds=1)
    if change in {"valid", "expanded", "legacy-key", "allowlist-expand"}:
        if change == "expanded":
            key.scopes = [*key.scopes, "write:documents"]
            db_session.add(key)
            db_session.commit()
        if change == "allowlist-expand":
            key.project_ids = None
            db_session.add(key)
            db_session.commit()
        assert "Credential-protected document" in str(asyncio.run(tool.execute({})))
        if change == "allowlist-expand":
            assert caller.granted_project_ids == [project.id]
        assert caller.granted_scopes == ["read:documents"]
        from backend.core.agent.authorized_tools import shell_authorized

        assert shell_authorized(session_factory, project.id, caller)
        return
    if change == "owner-tenant":
        normal_user.tenant_id = None
        db_session.add(normal_user)
    elif change == "delete":
        db_session.delete(key)
    else:
        field, value = {
            "revoke": ("revoked_at", past),
            "expire": ("expires_at", past),
            "rotate": ("rotation_grace_until", past),
            "freeze": ("rate_limit_per_minute", 0),
            "projects": ("project_ids", []),
            "malformed-project": ("project_ids", ["not-a-project"]),
            "scopes": ("scopes", []),
        }[change]
        setattr(key, field, value)
        db_session.add(key)
    db_session.commit()
    result = asyncio.run(tool.execute({}))
    assert "Permission denied" in str(result), result
    assert "Credential-protected document" not in str(result)
    from backend.core.agent.authorized_tools import shell_authorized

    assert not shell_authorized(session_factory, project.id, caller)


@pytest.mark.parametrize("change", ["deactivate", "scopes", "tenant", "valid"])
def test_service_account_is_refreshed(db_session, project, normal_user, change):
    from backend.core.agent.authorized_tools import agent_principal
    from backend.models.access.service_accounts import ServiceAccount

    account = ServiceAccount(
        tenant_id=project.tenant_id,
        name="Agent service",
        created_by=normal_user.id,
        scopes=["read:documents"],
    )
    db_session.add(account)
    db_session.flush()
    key = ApiKey(
        tenant_id=project.tenant_id,
        service_account_id=account.id,
        created_by=normal_user.id,
        name="Service credential",
        key_hash=uuid.uuid4().hex * 2,
        key_prefix="exk_svc",
        scopes=["read:documents"],
    )
    db_session.add(key)
    db_session.commit()
    caller = AuthUser(
        user_id=str(account.id),
        email="service@example.com",
        display_name="Service",
        principal_kind="service_account",
        tenant_id=project.tenant_id,
        api_key_id=key.id,
        granted_scopes=["read:documents"],
    )
    assert agent_principal(db_session, None, caller).user_id == str(account.id)
    if change == "deactivate":
        account.deactivated_at = datetime.now(timezone.utc)
    elif change == "scopes":
        account.scopes = []
    elif change == "tenant":
        caller.tenant_id = uuid.uuid4()
    db_session.add(account)
    db_session.commit()
    result = agent_principal(db_session, None, caller)
    assert result.user_id == (str(account.id) if change == "valid" else "")
