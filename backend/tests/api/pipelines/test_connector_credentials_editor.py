"""Editing a connection's sign-in from the Connections page, end to end."""

import uuid

import httpx
import pytest

from backend.core.connectors.security.crypto import decrypt_credentials, encrypt_credentials
from backend.models.connectors.accounts import ConnectorAccount
from backend.models.connectors.configs import ConnectorConfig
from backend.models.projects.members import ProjectMember
from backend.modules.permissions.role_lookup import role_id_for_key

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

OLD_KEY = "old-secret-value-111"
NEW_KEY = "new-secret-value-222"
PROBE = "backend.core.connectors.sources.http_dataset.source.probe_dataset"


@pytest.fixture(autouse=True)
def _offline_dataset_host(monkeypatch):
    # The source resolves the dataset host when it is built; the test host is fictional.
    from backend.core.connectors.sources.http_dataset import source as http_dataset_source

    monkeypatch.setattr(http_dataset_source, "_public_url", lambda value: value)


@pytest.fixture
def connector(db_session, project):
    row = ConnectorConfig(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        connector_type="http_dataset",
        display_name="Court Players",
        credentials_encrypted=encrypt_credentials({"api_key": OLD_KEY}),
        config_json={
            "dataset_url": "https://api.example.com/players.json",
            "data_format": "json",
            "output_table_name": "court_players",
            "primary_key": ["id"],
            "auth_type": "api_key_header",
            "auth_header_name": "X-API-Key",
        },
        status="error",
        consecutive_failures=3,
        last_error_kind="auth_revoked",
    )
    db_session.add(row)
    db_session.commit()
    db_session.refresh(row)
    return row


def _rejecting_probe(status: int):
    def probe(url, **_kwargs):
        request = httpx.Request("GET", url)
        raise httpx.HTTPStatusError(
            f"Client error '{status}' for url '{url}'",
            request=request,
            response=httpx.Response(status, request=request),
        )

    return probe


def _stored(db_session, connector) -> dict:
    db_session.expire_all()
    return decrypt_credentials(db_session.get(ConnectorConfig, connector.id).credentials_encrypted)


def test_status_lists_saved_secrets_without_values(admin_client, connector):
    response = admin_client.get(f"/api/connectors/{connector.id}/credentials")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["sign_in"] == "fields"
    assert body["can_edit"] is True
    assert body["saved"] == ["api_key"]
    assert body["auth_settings"] == {
        "auth_header_name": "X-API-Key",
        "auth_type": "api_key_header",
    }
    assert body["last_problem"].startswith("The API key or token was rejected")
    assert OLD_KEY not in response.text


def test_replacing_the_key_tests_it_and_returns_the_connection_to_service(
    admin_client, db_session, connector, monkeypatch
):
    monkeypatch.setattr(PROBE, lambda url, **_kwargs: None)
    response = admin_client.post(
        f"/api/connectors/{connector.id}/credentials",
        json={"credentials": {"api_key": NEW_KEY}, "keep_existing": True},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["connection_test"]["ok"] is True
    assert body["status"] == "active"
    assert body["consecutive_failures"] == 0
    assert body["last_error_kind"] is None
    assert NEW_KEY not in response.text
    assert _stored(db_session, connector) == {"api_key": NEW_KEY}


def test_a_rejected_key_is_saved_and_explained_in_plain_words(
    admin_client, db_session, connector, monkeypatch
):
    connector.status = "active"
    connector.last_error_kind = None
    db_session.add(connector)
    db_session.commit()
    monkeypatch.setattr(PROBE, _rejecting_probe(401))
    response = admin_client.post(
        f"/api/connectors/{connector.id}/credentials",
        json={"credentials": {"api_key": NEW_KEY}, "keep_existing": True},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["connection_test"] == {
        "ok": False,
        "tested": True,
        "kind": "auth_revoked",
        "message": (
            "The API key or token was rejected. Check that it is correct and still active."
        ),
        "detail": body["connection_test"]["detail"],
    }
    assert "401" in body["connection_test"]["detail"]
    assert body["status"] == "error"
    assert body["last_error_kind"] == "auth_revoked"
    assert NEW_KEY not in response.text


def test_switching_scheme_requires_its_secret_and_keeps_the_rest(
    admin_client, db_session, connector, monkeypatch
):
    monkeypatch.setattr(PROBE, lambda url, **_kwargs: None)
    missing = admin_client.post(
        f"/api/connectors/{connector.id}/credentials",
        json={
            "credentials": {},
            "keep_existing": True,
            "auth_settings": {"auth_type": "basic", "auth_username": "jordan@example.com"},
        },
    )
    assert missing.status_code == 400, missing.text
    assert missing.json()["detail"] == "Enter the password."
    assert _stored(db_session, connector) == {"api_key": OLD_KEY}

    switched = admin_client.post(
        f"/api/connectors/{connector.id}/credentials",
        json={
            "credentials": {"password": NEW_KEY},
            "keep_existing": True,
            "auth_settings": {
                "auth_type": "basic",
                "auth_username": "jordan@example.com",
                "auth_header_name": "",
            },
        },
    )
    assert switched.status_code == 200, switched.text
    config = switched.json()["config_json"]
    assert config["auth_type"] == "basic"
    assert config["auth_username"] == "jordan@example.com"
    assert "auth_header_name" not in config
    assert config["dataset_url"] == "https://api.example.com/players.json"
    assert _stored(db_session, connector) == {"api_key": OLD_KEY, "password": NEW_KEY}


def test_only_sign_in_settings_are_accepted(admin_client, connector):
    response = admin_client.post(
        f"/api/connectors/{connector.id}/credentials",
        json={
            "credentials": {},
            "keep_existing": True,
            "auth_settings": {"dataset_url": "https://elsewhere.example.com/x.json"},
        },
    )
    assert response.status_code == 400, response.text
    assert "dataset_url" in response.json()["detail"]


def test_without_keep_existing_the_whole_set_is_replaced(
    admin_client, db_session, connector, monkeypatch
):
    connector.credentials_encrypted = encrypt_credentials({"api_key": OLD_KEY, "password": "pw"})
    db_session.add(connector)
    db_session.commit()
    monkeypatch.setattr(PROBE, lambda url, **_kwargs: None)
    response = admin_client.post(
        f"/api/connectors/{connector.id}/credentials",
        json={"credentials": {"api_key": NEW_KEY}},
    )
    assert response.status_code == 200, response.text
    assert _stored(db_session, connector) == {"api_key": NEW_KEY}


def test_viewers_see_the_status_but_cannot_change_or_probe_secrets(
    user_client, db_session, project, normal_user, connector
):
    db_session.add(
        ProjectMember(
            project_id=project.id,
            user_id=normal_user.id,
            role_id=role_id_for_key(db_session, key="viewer", tenant_id=None),
        )
    )
    db_session.commit()
    status = user_client.get(f"/api/connectors/{connector.id}/credentials")
    assert status.status_code == 200, status.text
    assert status.json()["can_edit"] is False
    assert status.json()["saved"] == []
    denied = user_client.post(
        f"/api/connectors/{connector.id}/credentials",
        json={"credentials": {"api_key": NEW_KEY}, "keep_existing": True},
    )
    assert denied.status_code in (403, 404), denied.text
    assert _stored(db_session, connector) == {"api_key": OLD_KEY}


def test_a_secret_policy_will_not_release_is_saved_but_never_sent(
    admin_client, db_session, project, admin_user, connector, monkeypatch
):
    account = ConnectorAccount(
        tenant_id=project.tenant_id,
        owner_user_id=admin_user.id,
        connector_type="http_dataset",
        display_name="Court",
        credentials_encrypted=encrypt_credentials({"api_key": OLD_KEY}),
        resource_config=connector.config_json,
        status="revoked",
    )
    db_session.add(account)
    db_session.commit()
    connector.account_id = account.id
    db_session.add(connector)
    db_session.commit()

    def must_not_probe(url, **_kwargs):
        raise AssertionError("a revoked account's secret was sent to the provider")

    monkeypatch.setattr(PROBE, must_not_probe)
    response = admin_client.post(
        f"/api/connectors/{connector.id}/credentials",
        json={"credentials": {"api_key": NEW_KEY}, "keep_existing": True},
    )
    assert response.status_code == 200, response.text
    test = response.json()["connection_test"]
    assert test["tested"] is False
    assert test["message"].startswith("Saved, but Lodge could not test it")
    db_session.expire_all()
    stored = decrypt_credentials(db_session.get(ConnectorAccount, account.id).credentials_encrypted)
    assert stored == {"api_key": NEW_KEY}
    # Nothing proved the new key works, so the connection keeps saying why it
    # is in error instead of showing an error with no reason.
    saved = db_session.get(ConnectorConfig, connector.id)
    assert (saved.status, saved.last_error_kind) == ("error", "auth_revoked")
    assert saved.consecutive_failures == 0
