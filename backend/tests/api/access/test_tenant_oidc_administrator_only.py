"""SSO configuration writes are administrator-only, not just tenant.settings.write.

Whoever chooses the tenant's identity provider decides who signs in, so a role
grant carrying ``tenant.settings.write`` must not be enough to change it.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.config import settings
from backend.models.access.users import User
from backend.models.tenants.tenants import Tenant
from backend.tests.support.settings_writer import make_settings_writer

pytestmark = pytest.mark.integration

_BODY = {
    "provider_url": "https://idp.acme.com",
    "client_id": "client-id",
    "client_secret": "secret-value",
    "provider_name": "Acme SSO",
    "scopes": "openid email profile",
    "enabled": True,
    "allowed_email_domains": "acme.com",
    "auto_create_users": True,
    "require_invitation": False,
}
_URL = "/api/admin/tenant/oidc-config"


@pytest.fixture(autouse=True)
def sso_entitled(monkeypatch):
    monkeypatch.setattr(settings, "entitlement_sso_enabled", True)


@pytest.fixture
def tenant(db_session: Session) -> Tenant:
    tenant = Tenant(
        id=uuid.uuid4(),
        name=f"Acme {uuid.uuid4().hex[:6]}",
        slug=f"acme-{uuid.uuid4().hex[:8]}",
        status="active",
    )
    db_session.add(tenant)
    db_session.commit()
    return tenant


@pytest.fixture
def tid_header(tenant: Tenant) -> dict:
    return {"X-Tenant-Id": str(tenant.id)}


@pytest.fixture
def settings_writer(
    db_session: Session, normal_user: User, user_client: TestClient, tenant: Tenant
) -> TestClient:
    return make_settings_writer(db_session, normal_user, user_client, tenant)


def _assert_admin_only(res) -> None:
    assert res.status_code == 403, res.text
    assert "Only an administrator can" in res.json()["detail"]


def test_settings_writer_can_read_but_not_write(settings_writer) -> None:
    assert settings_writer.get(_URL).status_code == 200
    assert settings_writer.get(f"{_URL}/history").status_code == 200

    _assert_admin_only(settings_writer.put(_URL, json=_BODY))
    _assert_admin_only(settings_writer.patch(_URL, json={"enabled": False}))
    _assert_admin_only(settings_writer.delete(_URL))
    _assert_admin_only(settings_writer.post(f"{_URL}/domains/acme.com/challenge"))
    _assert_admin_only(settings_writer.post(f"{_URL}/domains/acme.com/verify"))
    _assert_admin_only(settings_writer.post(f"{_URL}/rollback/{uuid.uuid4()}"))


def test_administrator_can_still_write(admin_client: TestClient, tid_header) -> None:
    put = admin_client.put(_URL, headers=tid_header, json=_BODY)
    assert put.status_code == 200, put.text
    patch = admin_client.patch(_URL, headers=tid_header, json={"enabled": False})
    assert patch.status_code == 200, patch.text
    challenge = admin_client.post(f"{_URL}/domains/acme.com/challenge", headers=tid_header)
    assert challenge.status_code == 200, challenge.text
    assert admin_client.delete(_URL, headers=tid_header).status_code == 204
