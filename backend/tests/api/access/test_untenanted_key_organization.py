"""The account that sets up an instance has no home tenant. Its API key must still work.

The web app names an organization on every request. A key, or an MCP client using
one, does not, so the server picks the only organization the key can mean.
"""

from __future__ import annotations

import json
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.api.auth.api_key_principal import _default_tenant_id
from backend.modules.tenants.service import create_tenant
from backend.tests.api.access.oauth_mcp_support import (
    issue_key,
    make_project,
    make_user,
    no_admission_maintenance,  # noqa: F401
)
from backend.tests.api.agent.test_mcp_endpoint import _rpc, _tool_text
from backend.tests.conftest import DEFAULT_TEST_TENANT_ID

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("no_admission_maintenance")]


def _second_organization(session: Session) -> uuid.UUID:
    suffix = uuid.uuid4().hex[:8]
    tenant = create_tenant(session, name=f"Second {suffix}", slug=f"second-{suffix}")
    session.commit()
    return tenant.id


@pytest.mark.parametrize("project_limited", [False, True])
def test_setup_admin_key_opens_the_app_it_created(
    client: TestClient, db_session: Session, project_limited: bool
):
    admin = make_user(db_session, tenant_id=None, is_admin=True)
    project = make_project(db_session, admin)
    key = issue_key(
        db_session,
        admin,
        ["read:projects", "read:apps", "write:apps"],
        [project.id] if project_limited else None,
    )

    def call(tool: str, **arguments):
        error, text = _tool_text(
            _rpc(client, key, "tools/call", {"name": tool, "arguments": arguments})
        )
        assert not error, text
        return json.loads(text)

    app = call(
        "create_app_workspace", body={"project_id": str(project.id), "name": "Late deliveries"}
    )
    assert call("get_app_workspace", workspace_id=app["id"])["id"] == app["id"]


def test_two_organizations_are_ambiguous_unless_the_key_names_projects(db_session: Session):
    admin = make_user(db_session, tenant_id=None, is_admin=True)
    first = make_project(db_session, admin)
    assert _default_tenant_id(db_session, None) == DEFAULT_TEST_TENANT_ID

    # A new instance has the empty tenant migrations seed beside the real one.
    other = _second_organization(db_session)
    assert _default_tenant_id(db_session, None) == DEFAULT_TEST_TENANT_ID

    second = make_project(db_session, admin, tenant_id=other)

    assert _default_tenant_id(db_session, None) is None
    assert _default_tenant_id(db_session, [second.id]) == other
    assert _default_tenant_id(db_session, [first.id, second.id]) is None
    assert _default_tenant_id(db_session, []) is None


def test_someone_who_is_not_an_administrator_gets_no_default(
    client: TestClient, db_session: Session, monkeypatch
):
    from backend.api.auth import api_key_principal

    asked = []
    monkeypatch.setattr(api_key_principal, "_default_tenant_id", lambda *args: asked.append(args))
    person = make_user(db_session, tenant_id=None)
    key = issue_key(db_session, person, ["read:projects"])
    client.get("/api/auth/me", headers={"Authorization": f"Bearer {key}"})
    assert asked == []
