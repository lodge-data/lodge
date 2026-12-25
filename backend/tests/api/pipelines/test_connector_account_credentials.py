"""Account maintenance works before a data source is created, without disclosing secrets."""

import pytest

from backend.core.connectors.security.crypto import decrypt_credentials, encrypt_credentials
from backend.models.connectors.accounts import ConnectorAccount

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


@pytest.fixture
def account(db_session, project, admin_user):
    account = ConnectorAccount(
        tenant_id=project.tenant_id,
        owner_user_id=admin_user.id,
        connector_type="http_dataset",
        display_name="Shared research account",
        credentials_encrypted=encrypt_credentials({"api_key": "previous-example-key"}),
        resource_config={"auth_type": "api_key_header", "auth_header_name": "X-API-Key"},
    )
    db_session.add(account)
    db_session.commit()
    db_session.refresh(account)
    return account


def url(account, project):
    return f"/api/connectors/accounts/{account.id}/credentials?project_id={project.id}"


def test_owner_updates_an_unbound_account_without_returning_or_releasing_secrets(
    admin_client,
    db_session,
    project,
    account,
    monkeypatch,
):
    def no_probe(*args, **kwargs):
        pytest.fail("An account without a data source must not send credentials to a provider")

    monkeypatch.setattr("backend.api.connectors.credentials._test_connection", no_probe)
    status = admin_client.get(url(account, project))
    assert status.status_code == 200, status.text
    assert status.json()["saved"] == ["api_key"]
    assert "previous-example-key" not in status.text
    result = admin_client.post(
        url(account, project),
        json={
            "credentials": {"api_key": "replacement-example-key"},
            "keep_existing": True,
        },
    )
    assert result.status_code == 200, result.text
    assert result.json()["connection_test"]["tested"] is False
    assert "replacement-example-key" not in result.text
    db_session.expire_all()
    assert decrypt_credentials(
        db_session.get(ConnectorAccount, account.id).credentials_encrypted
    ) == {"api_key": "replacement-example-key"}


def test_another_user_cannot_inspect_or_replace_account_secrets(user_client, project, account):
    status = user_client.get(url(account, project))
    assert status.status_code in {403, 404}, status.text
    result = user_client.post(
        url(account, project), json={"credentials": {"api_key": "denied-example-key"}}
    )
    assert result.status_code in {403, 404}, result.text
    assert "previous-example-key" not in status.text


def test_invalid_secret_and_auth_setting_errors_do_not_echo_secrets(admin_client, project, account):
    result = admin_client.post(
        url(account, project), json={"credentials": {"api_key": {"private": "invalid-example-key"}}}
    )
    assert result.status_code == 400, result.text
    assert "invalid-example-key" not in result.text
    denied = admin_client.post(
        url(account, project),
        json={
            "credentials": {},
            "keep_existing": True,
            "auth_settings": {"dataset_url": "https://example.invalid"},
        },
    )
    assert denied.status_code == 400, denied.text


def test_provider_reconnect_replaces_the_same_account_without_creating_a_data_source(
    admin_client,
    db_session,
    project,
    account,
    monkeypatch,
):
    from urllib.parse import parse_qs, urlsplit

    from sqlmodel import select

    from backend.api.connectors import oauth
    from backend.core.connectors.oauth import get_provider
    from backend.models.connectors.configs import ConnectorConfig

    account.connector_type = "gmail"
    db_session.add(account)
    db_session.commit()
    monkeypatch.setattr(
        oauth,
        "build_authorize_url",
        lambda provider, redirect_uri, state, challenge, **kwargs: (
            f"https://accounts.example.invalid/?state={state}"
        ),
    )
    monkeypatch.setattr(
        oauth,
        "exchange_code_for_credentials",
        lambda *args, **kwargs: {
            "access_token": "replacement-example-token",
            "refresh_token": "replacement-example-refresh",
            "token_type": "Bearer",
            "expires_in": 3600,
        },
    )
    monkeypatch.setattr(oauth, "tenant_client_credentials", lambda *args: None)
    start = admin_client.get(
        f"/api/connectors/oauth/gmail/authorize?project_id={project.id}&account_id={account.id}&next=/projects/{project.id}/connections",
        follow_redirects=False,
    )
    assert start.status_code in {302, 307}, start.text
    state = parse_qs(urlsplit(start.headers["location"]).query)["state"][0]
    response = admin_client.get(
        f"/api/connectors/oauth/gmail/callback?code=example-code&state={state}",
        follow_redirects=False,
    )
    assert response.status_code == 302, response.text
    db_session.expire_all()
    restored = db_session.get(ConnectorAccount, account.id)
    assert restored.status == "active"
    assert (
        decrypt_credentials(restored.credentials_encrypted)[
            get_provider("gmail").stored_credential_key
        ]
        == "replacement-example-refresh"
    )
    assert (
        db_session.exec(
            select(ConnectorConfig).where(ConnectorConfig.account_id == account.id)
        ).all()
        == []
    )
