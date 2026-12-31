"""Tenant admins set up connector OAuth apps themselves."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.core.auth.local import hash_password
from backend.core.auth.tokens import issue_token_pair
from backend.models.access.users import User
from backend.models.events.domain_events import DomainEvent
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.modules.permissions.role_lookup import role_id_for_key
from backend.modules.tenants.secrets import get_secret, list_secret_keys, set_secret

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

CLIENT_SECRET = "s3cret-value-never-echoed"


@pytest.fixture(autouse=True)
def _no_deployment_clients(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.config import settings

    for name in (
        "google_drive_client_id",
        "google_drive_client_secret",
        "oidc_client_id",
        "oidc_client_secret",
        "microsoft_client_id",
        "microsoft_client_secret",
        "notion_client_id",
        "notion_client_secret",
    ):
        monkeypatch.setattr(settings, name, "")
    monkeypatch.setattr(settings, "connector_oauth_base_url", "https://lodge.example.org")


def _tenant(db_session: Session, slug: str) -> uuid.UUID:
    from backend.modules.tenants.service import create_tenant

    tenant = create_tenant(db_session, name=slug, slug=slug)
    db_session.commit()
    return tenant.id


def _user(db_session: Session, tenant_id: uuid.UUID, *, is_admin: bool) -> User:
    user = User(
        id=uuid.uuid4(),
        email=f"{uuid.uuid4().hex[:8]}@t.local",
        display_name="u",
        hashed_password=hash_password("test-password-1234"),
        is_admin=is_admin,
        is_active=True,
        tenant_id=tenant_id,
    )
    db_session.add(user)
    db_session.commit()
    return user


def _as(client: TestClient, user: User) -> TestClient:
    client.headers.update({"Authorization": f"Bearer {issue_token_pair(user).access_token}"})
    return client


@pytest.fixture
def acme(db_session: Session) -> tuple[uuid.UUID, Project, User]:
    tenant_id = _tenant(db_session, "acme-oauth-apps")
    admin = _user(db_session, tenant_id, is_admin=True)
    project = Project(id=uuid.uuid4(), tenant_id=tenant_id, name="P", owner_id=admin.id)
    db_session.add(project)
    db_session.commit()
    return tenant_id, project, admin


def _google(body: dict) -> dict:
    return next(app for app in body["apps"] if app["secret_namespace"] == "oauth.google")


def test_a_project_member_sees_setup_needed_but_cannot_configure(
    client: TestClient, db_session: Session, acme
) -> None:
    tenant_id, project, _ = acme
    member = _user(db_session, tenant_id, is_admin=False)
    db_session.add(
        ProjectMember(
            project_id=project.id,
            user_id=member.id,
            role_id=role_id_for_key(db_session, key="viewer", tenant_id=None),
        )
    )
    db_session.commit()

    res = _as(client, member).get(
        "/api/connectors/oauth/apps", params={"project_id": str(project.id)}
    )

    assert res.status_code == 200, res.text
    body = res.json()
    assert body["can_configure"] is False
    google = _google(body)
    assert google["status"] == "needs_client"
    assert {c["connector_type"] for c in google["connectors"]} == {
        "gmail",
        "google_calendar",
        "google_directory",
        "google_drive",
    }
    gmail = next(c for c in google["connectors"] if c["connector_type"] == "gmail")
    assert gmail["redirect_uri"] == "https://lodge.example.org/api/connectors/oauth/gmail/callback"
    assert "https://www.googleapis.com/auth/gmail.send" in gmail["scopes"]
    assert gmail["required_apis"] == ["Gmail API"]
    assert google["console_url"].startswith("https://console.cloud.google.com/")
    assert {app["secret_namespace"] for app in body["apps"]} >= {
        "oauth.google",
        "oauth.microsoft",
        "oauth.notion",
    }

    saved = client.put(
        "/api/connectors/oauth/gmail/tenant-client",
        json={"project_id": str(project.id), "client_id": "id", "client_secret": CLIENT_SECRET},
    )
    assert saved.status_code == 403
    assert list_secret_keys(db_session, tenant_id=tenant_id) == []

    # Without a project, the tenant view is for administrators only.
    assert client.get("/api/connectors/oauth/apps").status_code == 403


def test_a_non_member_cannot_read_a_project_setup(
    client: TestClient, db_session: Session, acme
) -> None:
    tenant_id, project, _ = acme
    outsider = _user(db_session, tenant_id, is_admin=False)

    res = _as(client, outsider).get(
        "/api/connectors/oauth/apps", params={"project_id": str(project.id)}
    )

    assert res.status_code == 404


def test_the_tenant_admin_saves_both_halves_and_nothing_is_echoed(
    client: TestClient, db_session: Session, acme
) -> None:
    tenant_id, project, admin = acme

    res = _as(client, admin).put(
        "/api/connectors/oauth/gmail/tenant-client",
        json={
            "project_id": str(project.id),
            "next": f"/projects/{project.id}/connections",
            "client_id": " tenant-client-id\n",
            "client_secret": CLIENT_SECRET,
        },
    )

    assert res.status_code == 200, res.text
    assert CLIENT_SECRET not in res.text
    assert "tenant-client-id" not in res.text
    assert res.json()["status"] == "ready_tenant_client"
    db_session.expire_all()
    assert get_secret(db_session, tenant_id=tenant_id, key="oauth.google.client_id") == (
        "tenant-client-id"
    )
    assert (
        get_secret(db_session, tenant_id=tenant_id, key="oauth.google.client_secret")
        == CLIENT_SECRET
    )
    event = db_session.exec(
        select(DomainEvent).where(DomainEvent.verb == "tenant.oauth_client.updated")
    ).one()
    assert event.tenant_id == tenant_id
    assert event.actor_id == admin.id
    assert event.payload == {"secret_namespace": "oauth.google", "connector_type": "gmail"}

    listed = client.get("/api/connectors/oauth/apps", params={"project_id": str(project.id)})
    assert _google(listed.json())["status"] == "ready_tenant_client"
    assert CLIENT_SECRET not in listed.text

    # The saved client is the one the authorize redirect uses.
    authorize = client.get(
        "/api/connectors/oauth/gmail/authorize",
        params={"project_id": str(project.id)},
        follow_redirects=False,
    )
    assert authorize.status_code == 307
    assert "client_id=tenant-client-id" in authorize.headers["location"]


def test_a_failed_write_leaves_neither_half(client: TestClient, db_session: Session, acme) -> None:
    tenant_id, project, admin = acme

    res = _as(client, admin).put(
        "/api/connectors/oauth/onedrive/tenant-client",
        json={"project_id": str(project.id), "client_id": "id", "client_secret": "x" * 5000},
    )

    assert res.status_code == 422
    db_session.expire_all()
    assert list_secret_keys(db_session, tenant_id=tenant_id) == []


def test_another_tenants_admin_cannot_write_through_the_project(
    client: TestClient, db_session: Session, acme
) -> None:
    tenant_id, project, _ = acme
    other_admin = _user(db_session, _tenant(db_session, "globex-oauth-apps"), is_admin=True)

    res = _as(client, other_admin).put(
        "/api/connectors/oauth/gmail/tenant-client",
        json={"project_id": str(project.id), "client_id": "id", "client_secret": CLIENT_SECRET},
    )

    assert res.status_code == 404
    assert list_secret_keys(db_session, tenant_id=tenant_id) == []


def test_the_tenant_view_reports_half_configured_and_deployment_clients(
    client: TestClient, db_session: Session, acme, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.config import settings

    tenant_id, _, admin = acme
    set_secret(db_session, tenant_id=tenant_id, key="oauth.notion.client_id", value="n")
    db_session.commit()
    monkeypatch.setattr(settings, "microsoft_client_id", "deployment-id")
    monkeypatch.setattr(settings, "microsoft_client_secret", "deployment-secret")

    res = _as(client, admin).get("/api/connectors/oauth/apps")

    assert res.status_code == 200, res.text
    apps = {app["secret_namespace"]: app for app in res.json()["apps"]}
    assert apps["oauth.notion"]["status"] == "half_configured"
    assert apps["oauth.microsoft"]["status"] == "ready_deployment_client"
    assert apps["oauth.google"]["status"] == "needs_client"
    assert "deployment-secret" not in res.text


def test_a_browser_reaching_authorize_too_early_gets_a_readable_page(
    client: TestClient, acme
) -> None:
    _, project, admin = acme

    res = _as(client, admin).get(
        "/api/connectors/oauth/gmail/authorize",
        params={"project_id": str(project.id)},
        headers={"Accept": "text/html,application/xhtml+xml"},
        follow_redirects=False,
    )

    assert res.status_code == 503
    assert res.headers["content-type"].startswith("text/html")
    assert "Gmail sign-in is not set up" in res.text
    assert "Return to Lodge" in res.text
    assert "/admin/integrations" not in res.text


def test_a_rejected_callback_in_a_browser_gets_a_readable_page(
    client: TestClient, acme, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.core.connectors.oauth import OAuthFlowError

    tenant_id, project, admin = acme
    _as(client, admin).put(
        "/api/connectors/oauth/gmail/tenant-client",
        json={"project_id": str(project.id), "client_id": "id", "client_secret": "wrong"},
    )

    def _reject(*_args, **_kwargs):
        raise OAuthFlowError("Token exchange failed: invalid_client.")

    monkeypatch.setattr("backend.api.connectors.oauth.exchange_code_for_credentials", _reject)
    authorize = client.get(
        "/api/connectors/oauth/gmail/authorize",
        params={"project_id": str(project.id)},
        follow_redirects=False,
    )
    state = authorize.headers["location"].split("state=")[1].split("&")[0]

    res = client.get(
        "/api/connectors/oauth/gmail/callback",
        params={"code": "c", "state": state},
        headers={"Accept": "text/html"},
    )

    assert res.status_code == 400
    assert "Gmail did not accept the sign-in" in res.text
    assert "invalid_client" not in res.text
    assert "try signing in again" in res.text


def test_every_oauth_provider_can_be_set_up_by_a_tenant() -> None:
    """A provider without guidance would silently vanish from the setup surface."""
    from backend.core.connectors.oauth import OAUTH_PROVIDERS

    for key, spec in OAUTH_PROVIDERS.items():
        assert spec.app is not None and spec.app.steps, key


def test_github_installation_link_uses_the_registered_tenant_app(
    client: TestClient, db_session: Session, acme
) -> None:
    from backend.core.connectors.oauth.github_installation import github_installation_url

    tenant_id, project, admin = acme
    signed_in = _as(client, admin)
    body = {
        "project_id": str(project.id),
        "client_id": "github-test-client",
        "client_secret": CLIENT_SECRET,
    }
    endpoint = "/api/connectors/oauth/github/tenant-client"
    assert signed_in.put(endpoint, json=body).status_code == 422
    assert list_secret_keys(db_session, tenant_id=tenant_id) == []
    assert signed_in.put(endpoint, json=body | {"app_slug": "../other"}).status_code == 422
    response = signed_in.put(endpoint, json=body | {"app_slug": "lodge-test-connector"})
    assert response.status_code == 200, response.text
    assert CLIENT_SECRET not in response.text
    assert github_installation_url(tenant_id) == (
        "https://github.com/apps/lodge-test-connector/installations/new"
    )


@pytest.mark.parametrize("same", ["client_secret", "signing_secret"])
def test_one_value_pasted_into_two_boxes_is_refused(client: TestClient, acme, same: str) -> None:
    _tenant_id, project, admin = acme
    keys = {"client_id": "1.2", "client_secret": "secret-a", "signing_secret": "secret-b"}

    res = _as(client, admin).put(
        "/api/connectors/oauth/slack/tenant-client",
        json={"project_id": str(project.id), **keys, same: " 1.2 "},
    )

    assert res.status_code == 422
    assert "are the same" in res.json()["detail"]


@pytest.mark.parametrize(
    ("answer", "said"),
    [
        ("bad_client_secret", "does not recognize the client ID or client secret"),
        ("invalid_code", "try signing in again"),
    ],
)
def test_a_setup_window_reports_why_the_provider_refused(
    client: TestClient, acme, monkeypatch: pytest.MonkeyPatch, answer: str, said: str
) -> None:
    from backend.core.connectors.oauth import OAuthFlowError

    state = _setup_window(client, acme)

    def _reject(*_args, **_kwargs):
        raise OAuthFlowError(f"Token endpoint refused the request: {answer}")

    monkeypatch.setattr("backend.api.connectors.oauth.exchange_code_for_credentials", _reject)
    res = client.get(
        "/api/connectors/oauth/slack/callback",
        params={"code": "c", "state": state},
        headers={"Accept": "text/html"},
    )

    assert res.status_code == 400
    assert said in res.text
    assert answer not in res.text
    assert "lodge.connector.failed" in res.text
    assert 'src="/connector-sign-in.js"' in res.text


def test_cancelling_in_a_setup_window_says_so(client: TestClient, acme) -> None:
    state = _setup_window(client, acme)

    res = client.get(
        "/api/connectors/oauth/slack/callback",
        params={"error": "access_denied", "state": state},
        headers={"Accept": "text/html"},
    )

    assert "Slack sign-in was cancelled" in res.text
    assert "lodge.connector.failed" in res.text


def _setup_window(client: TestClient, acme) -> str:
    _tenant_id, project, admin = acme
    _as(client, admin).put(
        "/api/connectors/oauth/slack/tenant-client",
        json={"project_id": str(project.id), "client_id": "1.2", "client_secret": "s"},
    )
    started = client.post(
        "/api/connectors/oauth/slack/start",
        json={
            "project_id": str(project.id),
            "next": f"/projects/{project.id}/connections",
            "config": {},
            "access": {"audience": "projects", "project_ids": [str(project.id)]},
        },
    )
    assert started.status_code == 200, started.text
    return started.json()["authorize_url"].split("state=")[1].split("&")[0]
