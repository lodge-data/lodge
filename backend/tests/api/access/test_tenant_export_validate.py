"""Integration tests for the tenant export validation endpoint."""

from __future__ import annotations

import uuid

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.config import settings
from backend.models.tenants.tenants import Tenant

pytestmark = pytest.mark.integration


@pytest.fixture
def fernet_key(monkeypatch: pytest.MonkeyPatch) -> str:
    key = Fernet.generate_key().decode("ascii")
    monkeypatch.setattr(settings, "tenant_export_encryption_key", key)
    return key


@pytest.fixture
def tenant(db_session: Session) -> Tenant:
    t = Tenant(
        name=f"Validate Test {uuid.uuid4().hex[:6]}",
        slug=f"validate-test-{uuid.uuid4().hex[:6]}",
        status="active",
    )
    db_session.add(t)
    db_session.commit()
    db_session.refresh(t)
    return t


class TestValidateAuthn:
    def test_unauthenticated_rejected(self, client: TestClient, tenant: Tenant) -> None:
        res = client.post(f"/api/admin/tenants/{tenant.id}/exports/{uuid.uuid4()}/validate")
        assert res.status_code in (401, 403)

    def test_non_admin_rejected(self, user_client: TestClient, tenant: Tenant) -> None:
        res = user_client.post(f"/api/admin/tenants/{tenant.id}/exports/{uuid.uuid4()}/validate")
        assert res.status_code == 403


class TestValidateEndpoint:
    def test_validates_real_archive(
        self,
        admin_client: TestClient,
        tenant: Tenant,
        fernet_key: str,
    ) -> None:
        # Create a real export, then validate it. Should pass
        # every gate end-to-end.
        created = admin_client.post(f"/api/admin/tenants/{tenant.id}/exports/run-now").json()
        export_id = created["id"]

        res = admin_client.post(f"/api/admin/tenants/{tenant.id}/exports/{export_id}/validate")
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["passed"] is True
        assert body["table_count"] >= 1
        assert body["manifest_tenant_id"] == str(tenant.id)
        names = {c["name"] for c in body["checks"]}
        assert {
            "size_limit",
            "decrypt",
            "zip_open",
            "manifest",
            "per_table_files",
            "tenants_row_present",
        } == names

    def test_validate_unknown_export_404s(
        self,
        admin_client: TestClient,
        tenant: Tenant,
        fernet_key: str,
    ) -> None:
        res = admin_client.post(f"/api/admin/tenants/{tenant.id}/exports/{uuid.uuid4()}/validate")
        assert res.status_code == 404

    def test_validate_without_key_500s(
        self,
        admin_client: TestClient,
        tenant: Tenant,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        # No configured key — endpoint refuses rather than
        # validating against an unconfigured key.
        monkeypatch.setattr(settings, "tenant_export_encryption_key", "")
        res = admin_client.post(f"/api/admin/tenants/{tenant.id}/exports/{uuid.uuid4()}/validate")
        assert res.status_code == 500
        assert "LODGE_TENANT_EXPORT_ENCRYPTION_KEY" in res.json()["detail"]

    def test_validate_after_key_rotation_fails_decrypt(
        self,
        admin_client: TestClient,
        tenant: Tenant,
        fernet_key: str,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        # Create the export under the original key.
        created = admin_client.post(f"/api/admin/tenants/{tenant.id}/exports/run-now").json()
        export_id = created["id"]

        # Rotate the key in-process. The original archive is now
        # validated against a wrong key — must fail at the
        # decrypt gate, not crash. This proves operators can
        # catch a key/archive desync via this endpoint.
        new_key = Fernet.generate_key().decode("ascii")
        monkeypatch.setattr(settings, "tenant_export_encryption_key", new_key)

        res = admin_client.post(f"/api/admin/tenants/{tenant.id}/exports/{export_id}/validate")
        assert res.status_code == 200
        body = res.json()
        assert body["passed"] is False
        decrypt_check = next(c for c in body["checks"] if c["name"] == "decrypt")
        assert decrypt_check["passed"] is False
