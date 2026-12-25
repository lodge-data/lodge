"""Project creation and app publishing through API keys.

``POST /api/projects`` takes ``write:projects`` and keeps the route's own
check: the person behind the key must hold the tenant capability that creates
projects. The app publication routes take ``read:apps`` / ``write:apps`` and
keep publishing's own checks (app.write, data read, the tenant integration
capability).
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.models.events.domain_events import DomainEvent
from backend.models.projects.projects import Project
from backend.modules.permissions.members import add_member
from backend.tests.api.access.oauth_mcp_support import (  # noqa: F401 - fixture import
    issue_key,
    make_project,
    make_user,
    no_admission_maintenance,
)
from backend.tests.conftest import DEFAULT_TEST_TENANT_ID

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("no_admission_maintenance")]

_JS = 'export default function App() { return "public"; }\n'
_THEME = {"mode": "light", "tone": "neutral", "tokens": {"--background": "oklch(1 0 0)"}}
_APPS = ["read:apps", "write:apps"]


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_a_key_with_write_projects_creates_a_project_in_its_tenant(
    client: TestClient, db_session: Session
) -> None:
    tenant_admin = make_user(db_session, is_admin=True)
    key = issue_key(db_session, tenant_admin, ["write:projects", "read:projects"])
    created = client.post("/api/projects", json={"name": "Line 4 rollout"}, headers=_bearer(key))
    assert created.status_code == 201, created.text
    project_id = uuid.UUID(created.json()["id"])
    project = db_session.get(Project, project_id)
    assert project is not None
    assert project.tenant_id == tenant_admin.tenant_id == DEFAULT_TEST_TENANT_ID
    assert project.owner_id == tenant_admin.id
    events = db_session.exec(
        select(DomainEvent).where(
            DomainEvent.project_id == project_id, DomainEvent.verb == "project.created"
        )
    ).all()
    assert len(events) == 1
    listed = client.get("/api/auth/me/projects", headers=_bearer(key)).json()
    assert str(project_id) in {row["id"] for row in listed}


def test_creating_a_project_needs_the_scope_and_the_persons_capability(
    client: TestClient, db_session: Session
) -> None:
    tenant_admin = make_user(db_session, is_admin=True)
    unscoped = issue_key(db_session, tenant_admin, ["read:projects"])
    refused = client.post("/api/projects", json={"name": "No scope"}, headers=_bearer(unscoped))
    assert refused.status_code == 403
    assert "write:projects" in refused.text

    member = make_user(db_session)
    member_key = issue_key(db_session, member, ["write:projects"])
    no_capability = client.post(
        "/api/projects", json={"name": "No role"}, headers=_bearer(member_key)
    )
    assert no_capability.status_code == 403
    assert "tenant.settings.write" in no_capability.text

    # A project-limited key is never a tenant-administration credential, even
    # for an administrator.
    owned = make_project(db_session, tenant_admin)
    limited = issue_key(db_session, tenant_admin, ["write:projects"], project_ids=[owned.id])
    confined = client.post("/api/projects", json={"name": "Limited"}, headers=_bearer(limited))
    assert confined.status_code == 403

    names = set(db_session.exec(select(Project.name)).all())
    assert not {"No scope", "No role", "Limited"} & names


def _app_workspace(client: TestClient, key: str, project: Project) -> dict:
    created = client.post(
        "/api/app-workspaces",
        json={"project_id": str(project.id), "name": "Roster"},
        headers=_bearer(key),
    )
    assert created.status_code == 201, created.text
    return created.json()


def test_a_key_publishes_republishes_and_unpublishes_an_app(
    client: TestClient, db_session: Session
) -> None:
    tenant_admin = make_user(db_session, is_admin=True)
    project = make_project(db_session, tenant_admin)
    key = issue_key(db_session, tenant_admin, _APPS)
    workspace = _app_workspace(client, key, project)
    url = f"/api/app-workspaces/{workspace['id']}/publication"
    body = {"revision": workspace["revision"], "javascript": _JS, "css": "", "theme": _THEME}

    before = client.get(url, headers=_bearer(key))
    assert before.status_code == 200, before.text
    assert before.json() == {
        "writeback_warnings": [],
        "writeback_review": {"scope": "app", "can_configure": False, "sources": []},
        "publication": None,
        "can_manage": True,
    }
    access = client.get(f"{url}/access", headers=_bearer(key))
    assert access.status_code == 200, access.text

    published = client.post(url, json=body, headers=_bearer(key))
    assert published.status_code == 200, published.text
    link = published.json()["publication"]["token"]
    assert link
    republished = client.post(
        url, json={**body, "javascript": _JS + "// v2\n"}, headers=_bearer(key)
    )
    assert republished.status_code == 200, republished.text
    assert republished.json()["publication"]["token"] == link

    unpublished = client.delete(url, headers=_bearer(key))
    assert unpublished.status_code == 204
    assert client.get(url, headers=_bearer(key)).json()["publication"] is None


def test_publishing_needs_write_apps_and_keeps_its_own_authorization(
    client: TestClient, db_session: Session
) -> None:
    tenant_admin = make_user(db_session, is_admin=True)
    project = make_project(db_session, tenant_admin)
    workspace = _app_workspace(client, issue_key(db_session, tenant_admin, _APPS), project)
    url = f"/api/app-workspaces/{workspace['id']}/publication"
    body = {"revision": workspace["revision"], "javascript": _JS, "theme": _THEME}

    read_only = issue_key(db_session, tenant_admin, ["read:apps"])
    assert client.get(url, headers=_bearer(read_only)).status_code == 200
    refused = client.post(url, json=body, headers=_bearer(read_only))
    assert refused.status_code == 403 and "write:apps" in refused.text
    assert client.delete(url, headers=_bearer(read_only)).status_code == 403

    # An editor can change the app but lacks the tenant integration capability
    # publishing requires; the scopes do not change that.
    editor = make_user(db_session)
    add_member(db_session, project_id=project.id, user_id=editor.id, role="editor")
    db_session.commit()
    editor_key = issue_key(db_session, editor, _APPS)
    denied = client.post(url, json=body, headers=_bearer(editor_key))
    assert denied.status_code == 403
    assert "tenant.integration.manage" in denied.text
    assert client.get(url, headers=_bearer(editor_key)).json()["can_manage"] is False
