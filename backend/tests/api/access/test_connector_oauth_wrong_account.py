"""A reconnect that comes back as a different provider account changes nothing.

The account chooser at the provider lets anyone reconnecting a shared login
pick their own account. Lodge keeps the login's credentials unless its owner
explicitly chose to switch to exactly the account that signed in.
"""

from urllib.parse import parse_qs, urlparse

import pytest
from sqlmodel import select

from backend.api.connectors import oauth_identity
from backend.api.connectors.oauth_identity import current_identity as real_current_identity
from backend.core.connectors.oauth.identity import IdentityUnavailable, ProviderIdentity
from backend.core.connectors.security.crypto import decrypt_credentials, encrypt_credentials
from backend.models.audit.logs import AuditLog
from backend.models.connectors.accounts import ConnectorAccount

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

DRIVE_READ = "https://www.googleapis.com/auth/drive.readonly"
SHEETS_WRITE = "https://www.googleapis.com/auth/spreadsheets"
INFO = ProviderIdentity(subject="google-sub-info", login="info@acme.example")
SGROVE = ProviderIdentity(subject="google-sub-sgrove", login="sgrove@acme.example")


@pytest.fixture(autouse=True)
def google_provider(monkeypatch):
    from backend.config import settings

    monkeypatch.setattr(settings, "google_drive_client_id", "test-google-client")
    monkeypatch.setattr(settings, "google_drive_client_secret", "test-google-secret")
    monkeypatch.setattr(
        "backend.api.connectors.oauth.exchange_code_for_credentials",
        lambda *_args, **_kwargs: {
            "refresh_token": "new-token",
            "scope": f"{DRIVE_READ} {SHEETS_WRITE} openid email",
        },
    )


def _signs_in_as(monkeypatch, identity):
    def answer(*_args, **_kwargs):
        if identity is None:
            raise IdentityUnavailable("Google did not say")
        return identity

    monkeypatch.setattr(oauth_identity, "identity_from_sign_in", answer)


@pytest.fixture
def shared_login(db_session, project, admin_user):
    account = ConnectorAccount(
        tenant_id=project.tenant_id,
        owner_user_id=admin_user.id,
        connector_type="google_drive",
        display_name="Shared Drive login",
        resource_config={},
        audience="projects",
        project_ids=[str(project.id)],
        allowed_actions=["read"],
        credentials_encrypted=encrypt_credentials({"refresh_token": "info-token"}),
        status="active",
        provider_subject=INFO.subject,
        provider_login=INFO.login,
    )
    db_session.add(account)
    db_session.commit()
    return account


def _authorize(client, project, account, **params):
    response = client.get(
        "/api/connectors/oauth/google_drive/authorize",
        params={"project_id": str(project.id), "account_id": str(account.id), **params},
        follow_redirects=False,
    )
    assert response.status_code == 307, response.text
    return parse_qs(urlparse(response.headers["location"]).query)


def _callback(client, query):
    return client.get(
        "/api/connectors/oauth/google_drive/callback",
        params={"code": "test-code", "state": query["state"][0]},
        follow_redirects=False,
    )


def _stored_token(db_session, account):
    db_session.refresh(account)
    return decrypt_credentials(account.credentials_encrypted)["refresh_token"]


def test_reconnect_asks_google_for_the_login_already_in_use(admin_client, project, shared_login):
    query = _authorize(admin_client, project, shared_login)

    assert query["login_hint"] == [INFO.login]
    assert query["prompt"] == ["select_account consent"]


def test_reconnect_as_another_account_keeps_the_old_credentials(
    admin_client, db_session, project, shared_login, monkeypatch
):
    query = _authorize(admin_client, project, shared_login)
    _signs_in_as(monkeypatch, SGROVE)

    response = _callback(admin_client, query)

    assert response.status_code == 302, response.text
    target = urlparse(response.headers["location"])
    assert target.path == f"/projects/{project.id}/connections"
    assert parse_qs(target.query) == {
        "connection_account": [str(shared_login.id)],
        "login_type": [shared_login.connector_type],
        "login_mismatch": [SGROVE.login],
        "expected_login": [INFO.login],
    }
    assert _stored_token(db_session, shared_login) == "info-token"
    assert shared_login.provider_login == INFO.login
    assert shared_login.previous_provider_login is None


def test_permission_upgrade_as_another_account_grants_nothing(
    admin_client, db_session, project, shared_login, monkeypatch
):
    query = _authorize(admin_client, project, shared_login, enable_sheets_update=True)
    _signs_in_as(monkeypatch, SGROVE)

    response = _callback(admin_client, query)

    assert response.status_code == 302, response.text
    assert parse_qs(urlparse(response.headers["location"]).query)["retry_flag"] == [
        "enable_sheets_update"
    ]
    assert _stored_token(db_session, shared_login) == "info-token"
    assert shared_login.allowed_actions == ["read"]


def test_reconnect_as_the_same_account_renews_the_sign_in(
    admin_client, db_session, project, shared_login, monkeypatch
):
    query = _authorize(admin_client, project, shared_login)
    _signs_in_as(monkeypatch, ProviderIdentity(subject=INFO.subject, login="Info@Acme.example"))

    response = _callback(admin_client, query)

    assert response.status_code == 302, response.text
    assert "login_mismatch" not in response.headers["location"]
    assert _stored_token(db_session, shared_login) == "new-token"
    assert shared_login.previous_provider_login is None


def test_confirmed_switch_moves_the_login_and_audits_both_accounts(
    admin_client, db_session, project, shared_login, monkeypatch
):
    query = _authorize(admin_client, project, shared_login, switch_to=SGROVE.login)
    assert query["login_hint"] == [SGROVE.login]
    _signs_in_as(monkeypatch, SGROVE)

    response = _callback(admin_client, query)

    assert response.status_code == 302, response.text
    assert "login_mismatch" not in response.headers["location"]
    assert _stored_token(db_session, shared_login) == "new-token"
    assert shared_login.provider_login == SGROVE.login
    assert shared_login.provider_subject == SGROVE.subject
    assert shared_login.previous_provider_login == INFO.login
    event = db_session.exec(
        select(AuditLog).where(AuditLog.event_type == "connector.account.login_switched")
    ).one()
    assert event.details["switched_from_provider_login"] == INFO.login
    assert event.details["provider_login"] == SGROVE.login


def test_confirmed_switch_still_refuses_a_third_account(
    admin_client, db_session, project, shared_login, monkeypatch
):
    query = _authorize(admin_client, project, shared_login, switch_to=SGROVE.login)
    _signs_in_as(monkeypatch, ProviderIdentity(subject="other", login="other@acme.example"))

    response = _callback(admin_client, query)

    assert "login_mismatch=other%40acme.example" in response.headers["location"]
    assert _stored_token(db_session, shared_login) == "info-token"


def test_reconnect_the_provider_will_not_name_changes_nothing(
    admin_client, db_session, project, shared_login, monkeypatch
):
    query = _authorize(admin_client, project, shared_login)
    _signs_in_as(monkeypatch, None)

    response = _callback(admin_client, query)

    assert response.status_code == 502
    assert _stored_token(db_session, shared_login) == "info-token"


def test_login_connected_before_identity_was_recorded_is_named_from_its_own_token(
    admin_client, db_session, project, shared_login, monkeypatch
):
    shared_login.provider_login = None
    shared_login.provider_subject = None
    db_session.add(shared_login)
    db_session.commit()
    monkeypatch.setattr(oauth_identity, "current_identity", real_current_identity)
    monkeypatch.setattr(
        "backend.core.connectors.oauth.account_tokens.account_credentials",
        lambda _session, _account: {"access_token": "info-access"},
    )
    asked = []

    def whoami(provider, stored_key, credentials):
        asked.append(credentials["access_token"])
        return INFO

    monkeypatch.setattr(oauth_identity, "identity_from_credentials", whoami)
    query = _authorize(admin_client, project, shared_login)
    _signs_in_as(monkeypatch, SGROVE)

    response = _callback(admin_client, query)

    assert asked == ["info-access"]
    assert "login_mismatch" in response.headers["location"]
    assert _stored_token(db_session, shared_login) == "info-token"
    assert shared_login.provider_login == INFO.login


def test_new_login_records_its_account_and_passes_a_suggested_hint(
    admin_client, db_session, project, monkeypatch
):
    response = admin_client.get(
        "/api/connectors/oauth/google_drive/authorize",
        params={"project_id": str(project.id), "login_hint": INFO.login},
        follow_redirects=False,
    )
    query = parse_qs(urlparse(response.headers["location"]).query)
    assert query["login_hint"] == [INFO.login]
    _signs_in_as(monkeypatch, INFO)

    assert _callback(admin_client, query).status_code == 302

    account = db_session.exec(select(ConnectorAccount)).one()
    assert (account.provider_login, account.provider_subject) == (INFO.login, INFO.subject)


def test_switch_needs_an_existing_login(admin_client, project):
    response = admin_client.get(
        "/api/connectors/oauth/google_drive/authorize",
        params={"project_id": str(project.id), "switch_to": SGROVE.login},
        follow_redirects=False,
    )
    assert response.status_code == 400
