"""Intuit revocation exercised through the authorized account endpoint."""

import base64
import json

import httpx
import pytest
import respx

from backend.core.connectors.providers.quickbooks.revoke import REVOKE_URL
from backend.core.connectors.security.crypto import encrypt_credentials
from backend.models.connectors.accounts import ConnectorAccount
from backend.models.projects.members import ProjectMember
from backend.modules.permissions.role_lookup import role_id_for_key
from backend.tests.conftest import _token_for

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


@pytest.fixture
def quickbooks_account(db_session, project, admin_user, monkeypatch):
    from backend.core.connectors.providers.quickbooks import revoke

    def client_credentials(spec, *, tenant_id):
        assert spec.key == "quickbooks"
        assert tenant_id == str(project.tenant_id)
        return "test-client", "test-secret"

    monkeypatch.setattr(revoke, "resolve_client_credentials", client_credentials)
    account = ConnectorAccount(
        tenant_id=project.tenant_id,
        owner_user_id=admin_user.id,
        connector_type="quickbooks",
        display_name="Accounting",
        credentials_encrypted=encrypt_credentials(
            {"refresh_token": "test-refresh", "oauth_client_tenant_id": str(project.tenant_id)}
        ),
    )
    db_session.add(account)
    db_session.commit()
    db_session.refresh(account)
    return account


def disconnect(client, project, account):
    return client.delete(
        f"/api/connectors/accounts/{account.id}", params={"project_id": str(project.id)}
    )


def test_disconnect_revokes_intuit_then_erases_tokens(
    admin_client, project, quickbooks_account, db_session
):
    with respx.mock() as mock:
        request = mock.post(REVOKE_URL).respond(200)
        response = disconnect(admin_client, project, quickbooks_account)
        assert response.status_code == 200, response.text
        assert request.call_count == 1
        sent = request.calls.last.request
        assert json.loads(sent.content) == {"token": "test-refresh"}
        assert sent.headers["content-type"] == "application/json"
        assert (
            sent.headers["authorization"]
            == "Basic " + base64.b64encode(b"test-client:test-secret").decode()
        )
        db_session.refresh(quickbooks_account)
        assert quickbooks_account.status == "revoked"
        assert quickbooks_account.credentials_encrypted == ""
        assert disconnect(admin_client, project, quickbooks_account).status_code == 200
        assert request.call_count == 1


@pytest.mark.parametrize("failure", [400, 401, 500, "timeout"])
def test_provider_failure_keeps_tokens_for_retry(
    admin_client, project, quickbooks_account, db_session, failure
):
    original = quickbooks_account.credentials_encrypted
    with respx.mock() as mock:
        request = mock.post(REVOKE_URL)
        if failure == "timeout":
            request.mock(side_effect=httpx.ReadTimeout("test-refresh test-secret"))
        else:
            request.respond(failure, json={"error": "test-refresh test-secret"})
        response = disconnect(admin_client, project, quickbooks_account)
        assert response.status_code == 502, response.text
        assert "test-refresh" not in response.text
        assert "test-secret" not in response.text
        db_session.refresh(quickbooks_account)
        assert quickbooks_account.status == "active"
        assert quickbooks_account.credentials_encrypted == original
        request.respond(200)
        assert disconnect(admin_client, project, quickbooks_account).status_code == 200


def test_unrelated_user_cannot_revoke_provider(
    client, project, quickbooks_account, normal_user, db_session
):
    db_session.add(
        ProjectMember(
            project_id=project.id,
            user_id=normal_user.id,
            role_id=role_id_for_key(db_session, key="admin", tenant_id=None),
        )
    )
    db_session.commit()
    client.headers.update({"Authorization": f"Bearer {_token_for(normal_user)}"})
    with respx.mock(assert_all_called=False) as mock:
        request = mock.post(REVOKE_URL).respond(200)
        assert disconnect(client, project, quickbooks_account).status_code in (403, 404)
        assert not request.called


def test_missing_app_configuration_keeps_tokens(
    admin_client, project, quickbooks_account, db_session, monkeypatch
):
    from backend.core.connectors.oauth.providers import OAuthConfigError
    from backend.core.connectors.providers.quickbooks import revoke

    def unavailable(*args, **kwargs):
        raise OAuthConfigError("test-secret")

    monkeypatch.setattr(revoke, "resolve_client_credentials", unavailable)
    response = disconnect(admin_client, project, quickbooks_account)
    assert response.status_code == 503
    assert "test-secret" not in response.text
    db_session.refresh(quickbooks_account)
    assert quickbooks_account.status == "active"
    assert quickbooks_account.credentials_encrypted


@pytest.mark.parametrize("token", ["test-access", None])
def test_access_token_fallback_and_missing_token(
    admin_client, project, quickbooks_account, db_session, token
):
    quickbooks_account.credentials_encrypted = encrypt_credentials(
        {
            "access_token": token,
            "oauth_client_tenant_id": str(project.tenant_id),
        }
    )
    db_session.add(quickbooks_account)
    db_session.commit()
    with respx.mock(assert_all_called=False) as mock:
        request = mock.post(REVOKE_URL).respond(200)
        response = disconnect(admin_client, project, quickbooks_account)
        if token:
            assert response.status_code == 200
            assert json.loads(request.calls.last.request.content) == {"token": token}
        else:
            assert response.status_code == 502
            assert not request.called
            db_session.refresh(quickbooks_account)
            assert quickbooks_account.credentials_encrypted
