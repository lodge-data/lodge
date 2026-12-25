"""Integration tests for per-tenant OIDC config CRUD.

Tests cover:
  - GET returns null when no config exists
  - PUT creates config (secret encrypted, not returned)
  - GET returns config with has_client_secret=True
  - PATCH updates a field
  - DELETE removes config
  - Non-admin 403
  - Missing X-Tenant-Id 400/422
  - Regression: client_secret never appears in responses
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.config import settings
from backend.models.tenants.tenants import Tenant

pytestmark = pytest.mark.integration

_PUT_BODY = {
    "provider_url": "https://idp.acme.com",
    "client_id": "test-client-id",
    "client_secret": "super-private-secret",
    "provider_name": "Acme SSO",
    "scopes": "openid email profile",
    "enabled": True,
    "allowed_email_domains": "acme.com",
    "auto_create_users": True,
    "require_invitation": False,
}


@pytest.fixture
def tenant(db_session: Session) -> Tenant:
    t = Tenant(
        id=uuid.uuid4(),
        name="Acme Corp",
        slug="acme-corp",
        status="active",
    )
    db_session.add(t)
    db_session.commit()
    db_session.refresh(t)
    return t


@pytest.fixture
def tid_header(tenant: Tenant) -> dict:
    return {"X-Tenant-Id": str(tenant.id)}


@pytest.fixture(autouse=True)
def sso_entitled(monkeypatch):
    monkeypatch.setattr(settings, "entitlement_sso_enabled", True)


class TestTenantOidcConfig:
    def test_get_returns_null_when_not_configured(self, admin_client: TestClient, tid_header: dict):
        resp = admin_client.get("/api/admin/tenant/oidc-config", headers=tid_header)
        assert resp.status_code == 200
        assert resp.json() is None

    def test_put_creates_config(self, admin_client: TestClient, tid_header: dict):
        resp = admin_client.put(
            "/api/admin/tenant/oidc-config",
            headers=tid_header,
            json=_PUT_BODY,
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["provider_url"] == "https://idp.acme.com"
        assert data["client_id"] == "test-client-id"
        assert data["has_client_secret"] is True
        assert data["provider_name"] == "Acme SSO"
        assert data["enabled"] is True
        assert data["allowed_email_domains"] == "acme.com"
        # Secret must never appear in any form
        assert "client_secret" not in data
        assert "client_secret_encrypted" not in data

    def test_put_rejected_without_sso_entitlement(
        self,
        admin_client: TestClient,
        tid_header: dict,
        monkeypatch,
    ):
        monkeypatch.setattr(settings, "entitlement_sso_enabled", False)
        resp = admin_client.put(
            "/api/admin/tenant/oidc-config",
            headers=tid_header,
            json=_PUT_BODY,
        )
        assert resp.status_code == 403
        assert "SSO add-on" in resp.json()["detail"]

    def test_get_returns_config_after_put(self, admin_client: TestClient, tid_header: dict):
        admin_client.put(
            "/api/admin/tenant/oidc-config",
            headers=tid_header,
            json=_PUT_BODY,
        )
        resp = admin_client.get("/api/admin/tenant/oidc-config", headers=tid_header)
        assert resp.status_code == 200
        data = resp.json()
        assert data["provider_url"] == "https://idp.acme.com"
        assert data["has_client_secret"] is True

    def test_patch_updates_field(self, admin_client: TestClient, tid_header: dict):
        admin_client.put(
            "/api/admin/tenant/oidc-config",
            headers=tid_header,
            json=_PUT_BODY,
        )
        resp = admin_client.patch(
            "/api/admin/tenant/oidc-config",
            headers=tid_header,
            json={"enabled": False, "provider_name": "Updated SSO"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["enabled"] is False
        assert data["provider_name"] == "Updated SSO"
        assert data["provider_url"] == "https://idp.acme.com"  # unchanged

    def test_put_idempotent_replaces_config(self, admin_client: TestClient, tid_header: dict):
        admin_client.put(
            "/api/admin/tenant/oidc-config",
            headers=tid_header,
            json=_PUT_BODY,
        )
        second = {**_PUT_BODY, "provider_url": "https://new-idp.acme.com"}
        resp = admin_client.put(
            "/api/admin/tenant/oidc-config",
            headers=tid_header,
            json=second,
        )
        assert resp.status_code == 200
        assert resp.json()["provider_url"] == "https://new-idp.acme.com"

    def test_delete_removes_config(self, admin_client: TestClient, tid_header: dict):
        admin_client.put(
            "/api/admin/tenant/oidc-config",
            headers=tid_header,
            json=_PUT_BODY,
        )
        resp = admin_client.delete("/api/admin/tenant/oidc-config", headers=tid_header)
        assert resp.status_code == 204

        resp = admin_client.get("/api/admin/tenant/oidc-config", headers=tid_header)
        assert resp.json() is None

    def test_delete_nonexistent_returns_404(self, admin_client: TestClient, tid_header: dict):
        resp = admin_client.delete("/api/admin/tenant/oidc-config", headers=tid_header)
        assert resp.status_code == 404

    def test_patch_nonexistent_returns_404(self, admin_client: TestClient, tid_header: dict):
        resp = admin_client.patch(
            "/api/admin/tenant/oidc-config",
            headers=tid_header,
            json={"enabled": False},
        )
        assert resp.status_code == 404

    def test_non_admin_gets_403(self, user_client: TestClient, tid_header: dict):
        resp = user_client.get("/api/admin/tenant/oidc-config", headers=tid_header)
        assert resp.status_code == 403

    def test_missing_tenant_header_rejected(self, admin_client: TestClient):
        resp = admin_client.get("/api/admin/tenant/oidc-config")
        assert resp.status_code in (400, 422)

    def test_secret_never_in_response(self, admin_client: TestClient, tid_header: dict):
        """Regression: plaintext client_secret must not appear in any response."""
        plaintext = "super-private-secret-regression-guard"
        admin_client.put(
            "/api/admin/tenant/oidc-config",
            headers=tid_header,
            json={**_PUT_BODY, "client_secret": plaintext},
        )
        resp = admin_client.get("/api/admin/tenant/oidc-config", headers=tid_header)
        assert plaintext not in resp.text
        assert "client_secret_encrypted" not in resp.text
