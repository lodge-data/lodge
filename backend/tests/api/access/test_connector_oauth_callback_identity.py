"""Provider redirects retain the reviewed user's authority under runtime RLS."""

from urllib.parse import parse_qs, urlparse

import pytest
from sqlalchemy import text
from sqlmodel import select

from backend.core.middleware.principal_context import get_access_principal
from backend.core.middleware.tenant_context import get_tenant_id
from backend.models.connectors.accounts import ConnectorAccount
from backend.models.connectors.configs import ConnectorConfig
from backend.models.projects.members import ProjectMember
from backend.modules.permissions.role_lookup import role_id_for_key
from backend.tests.support.http_fixtures import _create_user, _token_for

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

DRIVE_READ = "https://www.googleapis.com/auth/drive.readonly"
SHEETS_WRITE = "https://www.googleapis.com/auth/spreadsheets"
GMAIL_READ = "https://www.googleapis.com/auth/gmail.readonly"
GMAIL_SEND = "https://www.googleapis.com/auth/gmail.send"
#: Every Google sign-in asks which account it is, for the reconnect guard.
IDENTITY = {"openid", "email"}


@pytest.fixture(autouse=True)
def google_provider(monkeypatch):
    from backend.config import settings

    monkeypatch.setattr(settings, "google_drive_client_id", "test-google-client")
    monkeypatch.setattr(settings, "google_drive_client_secret", "test-google-secret")
    monkeypatch.setattr(
        "backend.api.connectors.oauth.exchange_code_for_credentials",
        lambda *_args, **_kwargs: {"refresh_token": "test-refresh", "scope": DRIVE_READ},
    )


def _authorize(client, project):
    response = client.get(
        "/api/connectors/oauth/google_drive/authorize",
        params={"project_id": str(project.id)},
        follow_redirects=False,
    )
    assert response.status_code == 307, response.text
    return parse_qs(urlparse(response.headers["location"]).query)["state"][0]


def _anonymous_redirect(client, state, provider="google_drive"):
    client.headers.pop("Authorization", None)
    client.cookies.delete("access_token")
    return client.get(
        f"/api/connectors/oauth/{provider}/callback",
        params={"code": "test-code", "state": state},
        follow_redirects=False,
    )


def test_callback_without_browser_credentials_creates_as_the_handshake_owner(
    admin_client, db_session, project, admin_user
):
    state = _authorize(admin_client, project)
    response = _anonymous_redirect(admin_client, state)
    assert response.status_code == 302, response.text
    connector = db_session.exec(select(ConnectorConfig)).one()
    account = db_session.get(ConnectorAccount, connector.account_id)
    assert connector.project_id == project.id
    assert connector.tenant_id == project.tenant_id
    assert account.owner_user_id == admin_user.id
    # This exercises the production runtime role, not a superuser that skips RLS.
    assert db_session.execute(
        text("SELECT NOT rolsuper AND NOT rolbypassrls FROM pg_roles WHERE rolname=current_user")
    ).scalar_one()


@pytest.mark.parametrize(
    ("actions", "expected"),
    [
        (["read"], {DRIVE_READ}),
        (["read", "google_drive.Row.update"], {DRIVE_READ, SHEETS_WRITE}),
    ],
)
def test_reviewed_actions_choose_google_scopes(admin_client, project, actions, expected):
    response = admin_client.post(
        "/api/connectors/oauth/google_drive/start",
        json={
            "project_id": str(project.id),
            "next": "/",
            "access": {"allowed_actions": actions},
        },
    )
    assert response.status_code == 200, response.text
    query = parse_qs(urlparse(response.json()["authorize_url"]).query)
    assert set(query["scope"][0].split()) == expected | IDENTITY


@pytest.mark.parametrize(
    ("provider", "flag", "action", "read", "write"),
    [
        ("gmail", "enable_gmail_send", "gmail.send", GMAIL_READ, GMAIL_SEND),
        (
            "google_drive",
            "enable_sheets_update",
            "google_drive.Row.update",
            DRIVE_READ,
            SHEETS_WRITE,
        ),
    ],
)
@pytest.mark.parametrize("consent", ["read", "write", "both", "cancel"])
def test_reconnect_enables_only_the_selected_action_after_consent(
    admin_client,
    db_session,
    project,
    admin_user,
    monkeypatch,
    provider,
    flag,
    action,
    read,
    write,
    consent,
):
    from backend.core.connectors.security.crypto import encrypt_credentials

    old_credentials = encrypt_credentials({"refresh_token": "old-read-token"})
    account = ConnectorAccount(
        tenant_id=project.tenant_id,
        owner_user_id=admin_user.id,
        connector_type=provider,
        display_name="Work",
        resource_config={"folder_ids": ["folder"]},
        audience="projects",
        project_ids=[str(project.id)],
        allowed_actions=["read"],
        background_enabled=True,
        credentials_encrypted=old_credentials,
        status="active",
    )
    db_session.add(account)
    db_session.commit()
    account_id = account.id
    granted = consent == "both"
    scopes = f"{read} {write}" if granted else write if consent == "write" else read
    monkeypatch.setattr(
        "backend.api.connectors.oauth.exchange_code_for_credentials",
        lambda *_args, **_kwargs: {"refresh_token": "new-google-token", "scope": scopes},
    )
    response = admin_client.get(
        f"/api/connectors/oauth/{provider}/authorize",
        params={
            "project_id": str(project.id),
            "account_id": str(account_id),
            flag: True,
            "next": "/",
        },
        follow_redirects=False,
    )
    assert response.status_code == 307, response.text
    query = parse_qs(urlparse(response.headers["location"]).query)
    assert set(query["scope"][0].split()) == {read, write} | IDENTITY
    db_session.refresh(account)
    assert account.allowed_actions == ["read"]

    state = query["state"][0]
    if consent == "cancel":
        callback = admin_client.get(
            f"/api/connectors/oauth/{provider}/callback",
            params={"state": state, "error": "access_denied"},
            follow_redirects=False,
        )
    else:
        callback = _anonymous_redirect(admin_client, state, provider=provider)
    declined = provider == "google_drive" and not granted
    # Cancelling at Google returns to Lodge instead of an error page.
    returned = granted or declined or consent == "cancel"
    assert callback.status_code == (302 if returned else 400), callback.text
    if consent == "cancel" and not declined:
        params = parse_qs(urlparse(callback.headers["location"]).query)
        assert params == {"signin": ["cancelled"]}
    if declined:
        params = parse_qs(urlparse(callback.headers["location"]).query)
        assert params == {"connection_account": [str(account_id)], "sheets_consent": ["declined"]}
    db_session.refresh(account)
    assert account.allowed_actions == (["read", action] if granted else ["read"])
    assert account.resource_config == {"folder_ids": ["folder"]}
    assert account.background_enabled is True
    assert account.project_ids == [str(project.id)]
    assert (account.credentials_encrypted != old_credentials) is granted
    assert db_session.exec(select(ConnectorAccount)).one().id == account_id


def test_sheets_upgrade_requires_existing_drive_login(admin_client, project):
    response = admin_client.get(
        "/api/connectors/oauth/google_drive/authorize",
        params={"project_id": str(project.id), "enable_sheets_update": True},
        follow_redirects=False,
    )
    assert response.status_code == 400


@pytest.mark.parametrize("when", ["before", "during"])
def test_sheets_reconnect_honors_write_policy(
    admin_client, project, db_session, admin_user, monkeypatch, when
):
    account = ConnectorAccount(
        tenant_id=project.tenant_id,
        owner_user_id=admin_user.id,
        connector_type="google_drive",
        display_name="Drive",
        credentials_encrypted="unchanged",
        status="active",
    )
    db_session.add(account)
    db_session.commit()

    def refuse_writes():
        response = admin_client.put(
            "/api/connectors/accounts/policy",
            json={"project_id": str(project.id), "allow_writes": False},
        )
        assert response.status_code == 200

    if when == "before":
        refuse_writes()
    response = admin_client.get(
        "/api/connectors/oauth/google_drive/authorize",
        params={
            "project_id": str(project.id),
            "account_id": str(account.id),
            "enable_sheets_update": True,
        },
        follow_redirects=False,
    )
    if when == "during":
        assert response.status_code == 307
        state = parse_qs(urlparse(response.headers["location"]).query)["state"][0]
        refuse_writes()
        monkeypatch.setattr(
            "backend.api.connectors.oauth.exchange_code_for_credentials",
            lambda *_args, **_kwargs: {
                "refresh_token": "new-google-token",
                "scope": f"{DRIVE_READ} {SHEETS_WRITE}",
            },
        )
        response = _anonymous_redirect(admin_client, state)
    assert response.status_code == 403
    db_session.refresh(account)
    assert account.allowed_actions == ["read"]
    assert account.credentials_encrypted == "unchanged"


def test_callback_refuses_an_owner_deactivated_since_sign_in(
    admin_client, db_session, project, admin_user
):
    state = _authorize(admin_client, project)
    admin_user.is_active = False
    db_session.add(admin_user)
    db_session.commit()
    response = _anonymous_redirect(admin_client, state)
    assert response.status_code == 403, response.text
    assert db_session.exec(select(ConnectorConfig)).all() == []


def test_invalid_state_cannot_restore_a_callback_writer(admin_client, project, monkeypatch):
    _authorize(admin_client, project)
    exchanged = []
    monkeypatch.setattr(
        "backend.api.connectors.oauth.exchange_code_for_credentials",
        lambda *_args, **_kwargs: exchanged.append(True),
    )
    response = _anonymous_redirect(admin_client, "wrong-state")
    assert response.status_code == 400
    assert exchanged == []


def test_callback_identity_restores_the_previous_context(app, db_session, project, admin_user):
    from backend.api.connectors.oauth_access import callback_identity

    previous_principal, previous_tenant = get_access_principal(), get_tenant_id()
    with callback_identity(project.id, admin_user.id) as tenant_id:
        assert get_access_principal().principal_id == str(admin_user.id)
        assert get_tenant_id() == tenant_id == project.tenant_id
    assert get_access_principal() == previous_principal
    assert get_tenant_id() == previous_tenant


def test_callback_rechecks_project_access_after_the_handshake(
    user_client, db_session, project, normal_user
):
    membership = ProjectMember(
        project_id=project.id,
        user_id=normal_user.id,
        role_id=role_id_for_key(db_session, key="editor", tenant_id=None),
    )
    db_session.add(membership)
    db_session.commit()
    state = _authorize(user_client, project)
    db_session.delete(membership)
    db_session.commit()
    response = _anonymous_redirect(user_client, state)
    assert response.status_code == 404, response.text
    assert db_session.exec(select(ConnectorConfig)).all() == []


@pytest.fixture
def platform_admin_client(client, db_session, project):
    """A platform admin who neither owns the project nor is a member of it."""
    admin = _create_user(db_session, email="platform-admin@test.local", is_admin=True)
    assert admin.id != project.owner_id
    client.headers["Authorization"] = f"Bearer {_token_for(admin)}"
    return client, admin


def test_a_platform_admin_outside_the_project_can_finish_the_sign_in_they_started(
    platform_admin_client, db_session, project
):
    client, admin = platform_admin_client
    response = _anonymous_redirect(client, _authorize(client, project))
    assert response.status_code == 302, response.text
    connector = db_session.exec(select(ConnectorConfig)).one()
    assert connector.project_id == project.id
    assert db_session.get(ConnectorAccount, connector.account_id).owner_user_id == admin.id


def test_callback_refuses_an_admin_demoted_since_the_handshake(
    platform_admin_client, db_session, project
):
    client, admin = platform_admin_client
    state = _authorize(client, project)
    admin.is_admin = False
    db_session.add(admin)
    db_session.commit()
    response = _anonymous_redirect(client, state)
    assert response.status_code == 404, response.text
    assert db_session.exec(select(ConnectorConfig)).all() == []


def test_gmail_setup_binding_preserves_permissions_reviewed_before_sign_in(
    admin_client, db_session, project, admin_user, monkeypatch
):
    monkeypatch.setattr(
        "backend.api.connectors.oauth.exchange_code_for_credentials",
        lambda *_args, **_kwargs: {
            "refresh_token": "gmail-test-token",
            "scope": f"{GMAIL_READ} {GMAIL_SEND}",
        },
    )
    access = {
        "audience": "projects",
        "project_ids": [str(project.id)],
        "allowed_actions": ["read", "gmail.send"],
        "background_enabled": True,
    }
    start = admin_client.post(
        "/api/connectors/oauth/gmail/start",
        json={"project_id": str(project.id), "next": "/", "access": access},
    )
    assert start.status_code == 200, start.text
    account_id = start.json()["account_id"]
    state = parse_qs(urlparse(start.json()["authorize_url"]).query)["state"][0]
    callback = _anonymous_redirect(admin_client, state, provider="gmail")
    assert callback.status_code == 200, callback.text

    admin_client.headers["Authorization"] = f"Bearer {_token_for(admin_user)}"
    bound = admin_client.post(
        "/api/connectors",
        json={
            "project_id": str(project.id),
            "connector_type": "gmail",
            "display_name": "Work Gmail",
            "account_id": account_id,
            "config": {"label_ids": ["SENT"]},
            "access": {"audience": "personal", "allowed_actions": ["read"]},
        },
    )
    assert bound.status_code == 200, bound.text
    account = db_session.exec(
        select(ConnectorAccount).where(ConnectorAccount.id == account_id)
    ).one()
    assert account.status == "active"
    assert account.resource_config == {"label_ids": ["SENT"]}
    assert {key: getattr(account, key) for key in access} == access


def test_setup_popup_completes_before_binding_selected_resources(
    admin_client, db_session, project, admin_user
):
    config = {"ingest": {"spreadsheets": "tables", "documents": "off"}}
    response = admin_client.post(
        "/api/connectors/oauth/google_drive/start",
        json={
            "project_id": str(project.id),
            "config": config,
            "next": "/",
            "access": {
                "audience": "projects",
                "project_ids": [str(project.id)],
                "background_enabled": True,
            },
        },
    )
    assert response.status_code == 200, response.text
    account_id = response.json()["account_id"]
    state = parse_qs(urlparse(response.json()["authorize_url"]).query)["state"][0]
    callback = _anonymous_redirect(admin_client, state)
    assert callback.status_code == 200, callback.text
    assert db_session.exec(select(ConnectorConfig)).all() == []
    account = db_session.exec(
        select(ConnectorAccount).where(ConnectorAccount.id == account_id)
    ).one()
    assert account.status == "configuring"
    assert account.allowed_actions == ["read"]
    admin_client.headers["Authorization"] = f"Bearer {_token_for(admin_user)}"
    bound = admin_client.post(
        "/api/connectors",
        json={
            "project_id": str(project.id),
            "connector_type": "google_drive",
            "display_name": "Selected sheets",
            "config": config,
            "account_id": account_id,
            "access": {
                "audience": "projects",
                "project_ids": [str(project.id)],
                "background_enabled": True,
            },
        },
    )
    assert bound.status_code == 200, bound.text
    assert bound.json()["config_json"] == config
