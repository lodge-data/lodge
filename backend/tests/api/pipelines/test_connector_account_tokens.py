"""Canonical refresh-token rotation and revocation at the provider request boundary."""

import time

import pytest

from backend.core.connectors.oauth.account_tokens import credential_reader
from backend.core.connectors.security.crypto import decrypt_credentials, encrypt_credentials
from backend.core.connectors.security.grants import bind_account
from backend.models.connectors.accounts import ConnectorAccount
from backend.models.connectors.configs import ConnectorConfig

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


@pytest.mark.parametrize(
    "provider,token_key",
    [
        ("airtable", "api_key"),
        ("github", "personal_access_token"),
        ("onedrive", "access_token"),
        ("gmail", "access_token"),
    ],
)
def test_runtime_refresh_is_saved_once_and_revocation_stops_next_request(
    provider,
    token_key,
    db_session,
    session_factory,
    project,
    admin_user,
    monkeypatch,
):
    account = ConnectorAccount(
        tenant_id=project.tenant_id,
        owner_user_id=admin_user.id,
        connector_type=provider,
        display_name="Work account",
        resource_config={},
        credentials_encrypted=encrypt_credentials(
            {token_key: "expired", "refresh_token": "old-refresh", "expires_at": time.time() - 10}
        ),
    )
    db_session.add(account)
    db_session.flush()
    connector = ConnectorConfig(
        project_id=project.id,
        tenant_id=project.tenant_id,
        connector_type=provider,
        display_name="Source",
        credentials_encrypted="",
    )
    bind_account(connector, account)
    db_session.add(connector)
    db_session.commit()
    calls = []

    def refresh(spec, token, **kwargs):
        calls.append(token)
        return {"access_token": "new-access", "refresh_token": "new-refresh", "expires_in": 3600}

    monkeypatch.setattr(
        "backend.core.connectors.oauth.account_tokens.refresh_access_token", refresh
    )
    read = credential_reader(
        session_factory, connector, {"__lodge_actor_id": str(admin_user.id)}, {}
    )
    assert read()[token_key] == "new-access"
    assert read()[token_key] == "new-access"
    assert calls == ["old-refresh"]
    db_session.refresh(account)
    assert decrypt_credentials(account.credentials_encrypted)["refresh_token"] == "new-refresh"
    account.status = "revoked"
    account.credentials_encrypted = ""
    db_session.add(account)
    db_session.commit()
    from fastapi import HTTPException

    with pytest.raises(HTTPException):
        read()
    assert calls == ["old-refresh"]
