"""Custom-domain app routing over MCP preserves tenant authority and audit."""

import json

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.models.audit.logs import AuditLog
from backend.models.projects.projects import Project
from backend.tests.api.access.oauth_mcp_support import (
    issue_key,
    make_user,
    no_admission_maintenance,  # noqa: F401
)
from backend.tests.api.access.test_public_app_organization_access import (
    _domain_id,
    _organization_app,
    acme_domain,  # noqa: F401
)
from backend.tests.support.database_fixtures import DEFAULT_TEST_TENANT_ID

pytestmark = pytest.mark.integration


@pytest.mark.usefixtures("no_admission_maintenance", "acme_domain")
def test_mcp_domain_landing_requires_explicit_tenant_grant_and_audits_changes(
    publisher: TestClient, db_session: Session, project: Project
) -> None:
    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)
    workspace, _ = _organization_app(publisher, project)
    domain_id = str(_domain_id(db_session))
    admin = make_user(db_session, is_admin=True)
    key = issue_key(db_session, admin, ["manage:app-domains"])
    old_key = issue_key(db_session, admin, ["read:apps", "write:apps"])
    confined_key = issue_key(db_session, admin, ["manage:app-domains"], [project.id])

    def rpc(token, method, params):
        response = publisher.post(
            "/api/mcp",
            headers={"Authorization": f"Bearer {token}"},
            json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
        )
        assert response.status_code == 200, response.text
        return response.json()["result"]

    def call(token, name, arguments):
        return rpc(token, "tools/call", {"name": name, "arguments": arguments})

    names = {tool["name"] for tool in rpc(key, "tools/list", {})["tools"]}
    assert {
        "list_tenant_domains",
        "list_landing_apps",
        "list_domain_landings",
        "set_domain_landing",
        "delete_domain_landing",
    } <= names
    assert "set_domain_landing" not in {
        tool["name"] for tool in rpc(old_key, "tools/list", {})["tools"]
    }
    args = {"domain_id": domain_id, "body": {"path": "/", "app_workspace_id": workspace["id"]}}
    assert call(old_key, "set_domain_landing", args)["isError"]
    assert call(confined_key, "set_domain_landing", args)["isError"]
    result = call(key, "set_domain_landing", args)
    assert not result["isError"], result
    landing = json.loads(result["content"][0]["text"])[0]
    assert landing["live"] is True
    result = call(
        key, "delete_domain_landing", {"domain_id": domain_id, "landing_id": landing["id"]}
    )
    assert not result["isError"], result
    events = db_session.exec(select(AuditLog).where(AuditLog.target_id == landing["id"])).all()
    assert {event.event_type for event in events} >= {
        "app_domain_landing.set",
        "app_domain_landing.removed",
    }
    assert all(event.details.get("api_key_id") for event in events)


@pytest.mark.usefixtures("acme_domain")
def test_domain_landing_rolls_back_if_audit_fails(
    publisher: TestClient, db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.core.ops.audit_log import AuditLogWriteError
    from backend.enterprise.api import admin_tenant_domains

    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)
    workspace, _ = _organization_app(publisher, project)
    domain_id = _domain_id(db_session)

    class RequestSession:
        def __enter__(self):
            return db_session

        def __exit__(self, exc_type, _exc, _traceback):
            if exc_type:
                db_session.rollback()
            return False

    def fail_audit(**_kwargs):
        raise AuditLogWriteError("audit unavailable")

    monkeypatch.setattr(admin_tenant_domains, "get_session", RequestSession)
    monkeypatch.setattr(admin_tenant_domains, "record_event", fail_audit)
    with pytest.raises(AuditLogWriteError):
        publisher.put(
            f"/api/admin/tenant/domains/{domain_id}/landings",
            json={"path": "/", "app_workspace_id": workspace["id"]},
        )
    listed = publisher.get(f"/api/admin/tenant/domains/{domain_id}/landings")
    assert listed.status_code == 200 and listed.json() == []
