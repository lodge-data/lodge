"""Shared registration permissions, encryption, fallback and atomic writes."""

import uuid

import pytest
from sqlmodel import select

from backend.core.connectors.oauth.providers import QUICKBOOKS_OAUTH, resolve_client_credentials
from backend.models.connectors.oauth_apps import PlatformOAuthApp
from backend.models.events.domain_events import DomainEvent
from backend.modules.tenants.secrets import set_secret
from backend.tests.api.access.test_connector_oauth_apps import _as, _tenant, _user

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


@pytest.fixture(autouse=True)
def _control_pool_after_router_import(client, session_factory, monkeypatch):
    # First router imports initialize workers, which register their control pool.
    # Restore the test transaction after those imports, before authenticating.
    monkeypatch.setattr("backend.core.db.session._control_session_factory", session_factory)


BODY = {"client_id": "example-client", "client_secret": "example-secret"}
URL = "/api/connectors/oauth/quickbooks/platform-client"


def test_platform_app_shared_and_encrypted(client, db_session):
    operator = _user(db_session, None, is_admin=True)
    client = _as(client, operator)
    response = client.put(URL, json=BODY)
    assert response.status_code == 200, response.text
    assert response.json()["configuration_scope"] == "platform"
    assert "example-secret" not in response.text
    row = db_session.exec(select(PlatformOAuthApp)).one()
    assert "example-secret" not in row.credentials_encrypted
    for slug in ("shared-one", "shared-two"):
        tenant_id = _tenant(db_session, slug)
        assert resolve_client_credentials(QUICKBOOKS_OAUTH, tenant_id=tenant_id) == (
            "example-client",
            "example-secret",
        )
    # A tenant's explicitly configured app retains precedence.
    set_secret(
        db_session,
        tenant_id=tenant_id,
        key="oauth.quickbooks.client_id",
        value="own-id",
        actor_id=operator.id,
    )
    set_secret(
        db_session,
        tenant_id=tenant_id,
        key="oauth.quickbooks.client_secret",
        value="own-secret",
        actor_id=operator.id,
    )
    db_session.commit()
    assert resolve_client_credentials(QUICKBOOKS_OAUTH, tenant_id=tenant_id) == (
        "own-id",
        "own-secret",
    )
    apps = client.get("/api/connectors/oauth/apps")
    assert apps.status_code == 200
    assert apps.json()["can_configure"] is True
    assert all(app["configuration_scope"] == "platform" for app in apps.json()["apps"])
    events = db_session.exec(
        select(DomainEvent).where(DomainEvent.verb == "platform.oauth_client.updated")
    ).all()
    assert len(events) == 1
    assert "example-secret" not in str(events[0].payload)


@pytest.mark.parametrize("is_admin", [False, True])
def test_tenant_cannot_change_platform_app(client, db_session, is_admin):
    tenant_id = _tenant(db_session, "not-platform")
    user = _user(db_session, tenant_id, is_admin=is_admin)
    response = _as(client, user).put(URL, json=BODY)
    assert response.status_code == 403
    assert db_session.exec(select(PlatformOAuthApp)).first() is None


def test_platform_write_rejects_project_and_blank_secret(client, db_session):
    operator = _user(db_session, None, is_admin=True)
    client = _as(client, operator)
    assert client.put(URL, json={**BODY, "project_id": str(uuid.uuid4())}).status_code == 422
    assert client.put(URL, json={**BODY, "client_secret": "  "}).status_code == 422
    assert db_session.exec(select(PlatformOAuthApp)).first() is None


def test_platform_write_rolls_back_if_audit_fails(client, db_session, monkeypatch):
    operator = _user(db_session, None, is_admin=True)
    client = _as(client, operator)
    assert client.put(URL, json=BODY).status_code == 200

    def fail(*args, **kwargs):
        raise RuntimeError("audit unavailable")

    monkeypatch.setattr("backend.api.connectors.oauth_apps.emit_domain_event", fail)
    with pytest.raises(RuntimeError, match="audit unavailable"):
        client.put(URL, json={**BODY, "client_secret": "replacement"})
    db_session.rollback()
    assert resolve_client_credentials(QUICKBOOKS_OAUTH) == ("example-client", "example-secret")


def test_scoped_system_admin_cannot_change_platform_app(client, db_session):
    tenant_id = _tenant(db_session, "operator-scope")
    operator = _user(db_session, None, is_admin=True)
    response = _as(client, operator).put(URL, json=BODY, headers={"X-Tenant-Id": str(tenant_id)})
    assert response.status_code == 403
    assert db_session.exec(select(PlatformOAuthApp)).first() is None


def test_shared_app_authorize_uses_shared_client(client, db_session):
    from urllib.parse import parse_qs, urlparse

    from backend.models.projects.projects import Project

    operator = _user(db_session, None, is_admin=True)
    assert _as(client, operator).put(URL, json=BODY).status_code == 200
    tenant_id = _tenant(db_session, "customer-consent")
    customer = _user(db_session, tenant_id, is_admin=True)
    project = Project(name="Customer books", owner_id=customer.id, tenant_id=tenant_id)
    db_session.add(project)
    db_session.commit()
    response = _as(client, customer).get(
        "/api/connectors/oauth/quickbooks/authorize",
        params={"project_id": str(project.id)},
        follow_redirects=False,
    )
    assert response.status_code in (302, 307), response.text
    query = parse_qs(urlparse(response.headers["location"]).query)
    assert query["client_id"] == [BODY["client_id"]]
    assert query["scope"] == ["com.intuit.quickbooks.accounting"]
    assert "state" in query
    assert BODY["client_secret"] not in response.headers["location"]


def test_platform_app_participates_in_key_rotation(db_session, monkeypatch):
    from backend.config import settings
    from backend.core.connectors.security.crypto import decrypt_credentials, encrypt_credentials
    from backend.core.ops.secrets_health import reencrypt_all

    previous = settings.secret_key
    row = PlatformOAuthApp(
        namespace="oauth.quickbooks", credentials_encrypted=encrypt_credentials(BODY)
    )
    db_session.add(row)
    db_session.commit()
    monkeypatch.setattr(settings, "secret_key", "new-test-encryption-key-for-platform-oauth")
    result = reencrypt_all(db_session, previous_secret_key=previous)
    category = next(c for c in result.categories if c.label == "platform_oauth_apps")
    assert category.rewrapped == 1
    db_session.refresh(row)
    assert decrypt_credentials(row.credentials_encrypted) == BODY


def test_quickbooks_tenant_sandbox_environment_stays_isolated_from_production(
    client, db_session
):
    from backend.api.connectors.oauth_account_state import build_callback_credentials
    from backend.core.connectors.oauth.quickbooks_callback import quickbooks_environment
    from backend.core.connectors.sources.quickbooks import QuickBooksSource

    operator = _user(db_session, None, is_admin=True)
    assert _as(client, operator).put(URL, json=BODY).status_code == 200

    sandbox_tenant = _tenant(db_session, "qbo-sandbox")
    sandbox_admin = _user(db_session, sandbox_tenant, is_admin=True)
    prod_tenant = _tenant(db_session, "qbo-prod")

    # Non-QuickBooks providers refuse QuickBooks environment selection.
    bad_provider = _as(client, sandbox_admin).put(
        "/api/connectors/oauth/gmail/tenant-client",
        json={**BODY, "environment": "sandbox"},
    )
    assert bad_provider.status_code == 422

    # Invalid environment values are rejected by schema validation.
    bad_env = _as(client, sandbox_admin).put(
        "/api/connectors/oauth/quickbooks/tenant-client",
        json={**BODY, "environment": "staging"},
    )
    assert bad_env.status_code == 422

    # Saving a Sandbox tenant client scopes sandbox strictly to that tenant.
    saved = _as(client, sandbox_admin).put(
        "/api/connectors/oauth/quickbooks/tenant-client",
        json={"client_id": "sb-id", "client_secret": "sb-secret", "environment": "sandbox"},
    )
    assert saved.status_code == 200, saved.text
    assert quickbooks_environment(sandbox_tenant, has_tenant_client=True) == "sandbox"
    assert quickbooks_environment(prod_tenant, has_tenant_client=False) == "production"

    creds, _, _ = build_callback_credentials(
        source_spec=QuickBooksSource.spec(),
        provider_spec=QUICKBOOKS_OAUTH,
        token_response={"access_token": "at-sb", "refresh_token": "rt-sb", "expires_in": 3600},
        tenant_id=sandbox_tenant,
        tenant_client=("sb-id", "sb-secret"),
        quickbooks_realm="9341451234567890",
    )
    assert creds["environment"] == "sandbox"
    assert creds["realm_id"] == "9341451234567890"

    # Replacing the tenant client without sandbox resets it back to production.
    reset = _as(client, sandbox_admin).put(
        "/api/connectors/oauth/quickbooks/tenant-client",
        json={"client_id": "live-id", "client_secret": "live-secret"},
    )
    assert reset.status_code == 200, reset.text
    assert quickbooks_environment(sandbox_tenant, has_tenant_client=True) == "production"


def test_quickbooks_platform_client_supports_sandbox_environment(client, db_session):
    from backend.core.connectors.oauth.quickbooks_callback import quickbooks_environment

    operator = _user(db_session, None, is_admin=True)
    res = _as(client, operator).put(URL, json={**BODY, "environment": "sandbox"})
    assert res.status_code == 200, res.text
    assert quickbooks_environment(None, has_tenant_client=False) == "sandbox"

    res_prod = _as(client, operator).put(URL, json=BODY)
    assert res_prod.status_code == 200, res_prod.text
    assert quickbooks_environment(None, has_tenant_client=False) == "production"
