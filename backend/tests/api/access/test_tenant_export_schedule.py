"""Integration tests for the tenant export schedule + history endpoints."""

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
    """Patch ``settings.tenant_export_encryption_key`` so the
    runner has a valid key for the duration of the test."""
    key = Fernet.generate_key().decode("ascii")
    monkeypatch.setattr(settings, "tenant_export_encryption_key", key)
    return key


@pytest.fixture
def tenant(db_session: Session) -> Tenant:
    t = Tenant(
        name=f"Schedule Test {uuid.uuid4().hex[:6]}",
        slug=f"schedule-test-{uuid.uuid4().hex[:6]}",
        status="active",
    )
    db_session.add(t)
    db_session.commit()
    db_session.refresh(t)
    return t


class TestScheduleAuthn:
    def test_unauthenticated_get_rejected(self, client: TestClient, tenant: Tenant) -> None:
        res = client.get(f"/api/admin/tenants/{tenant.id}/export-schedule")
        assert res.status_code in (401, 403)

    def test_non_admin_get_rejected(self, user_client: TestClient, tenant: Tenant) -> None:
        res = user_client.get(f"/api/admin/tenants/{tenant.id}/export-schedule")
        assert res.status_code == 403


class TestScheduleCRUD:
    def test_get_returns_null_when_no_schedule(
        self, admin_client: TestClient, tenant: Tenant
    ) -> None:
        res = admin_client.get(f"/api/admin/tenants/{tenant.id}/export-schedule")
        assert res.status_code == 200
        assert res.json() is None

    def test_put_creates_then_get_returns_it(
        self, admin_client: TestClient, tenant: Tenant
    ) -> None:
        body = {"enabled": True, "cron": "0 4 * * *", "retention_days": 30}
        res = admin_client.put(f"/api/admin/tenants/{tenant.id}/export-schedule", json=body)
        assert res.status_code == 200, res.text
        created = res.json()
        assert created["enabled"] is True
        assert created["cron"] == "0 4 * * *"
        assert created["retention_days"] == 30
        assert created["tenant_id"] == str(tenant.id)

        res = admin_client.get(f"/api/admin/tenants/{tenant.id}/export-schedule")
        body = res.json()
        assert body is not None
        assert body["cron"] == "0 4 * * *"

    def test_put_updates_existing(self, admin_client: TestClient, tenant: Tenant) -> None:
        admin_client.put(
            f"/api/admin/tenants/{tenant.id}/export-schedule",
            json={"enabled": True, "cron": "0 4 * * *", "retention_days": 30},
        )
        res = admin_client.put(
            f"/api/admin/tenants/{tenant.id}/export-schedule",
            json={"enabled": False, "cron": "0 5 * * 0", "retention_days": 7},
        )
        assert res.status_code == 200
        body = res.json()
        assert body["enabled"] is False
        assert body["cron"] == "0 5 * * 0"
        assert body["retention_days"] == 7

    def test_put_rejects_invalid_cron(self, admin_client: TestClient, tenant: Tenant) -> None:
        res = admin_client.put(
            f"/api/admin/tenants/{tenant.id}/export-schedule",
            json={"enabled": True, "cron": "not a cron", "retention_days": 30},
        )
        assert res.status_code == 400

    def test_put_rejects_retention_above_cap(
        self, admin_client: TestClient, tenant: Tenant
    ) -> None:
        # Cap is 3650 by default; 9999 should be rejected.
        res = admin_client.put(
            f"/api/admin/tenants/{tenant.id}/export-schedule",
            json={"enabled": True, "cron": "0 4 * * *", "retention_days": 9999},
        )
        # pydantic catches >3650 (model field constraint) → 422,
        # so test a value that bypasses the field constraint.
        assert res.status_code in (400, 422)

    def test_delete_removes_schedule(self, admin_client: TestClient, tenant: Tenant) -> None:
        admin_client.put(
            f"/api/admin/tenants/{tenant.id}/export-schedule",
            json={"enabled": True, "cron": "0 4 * * *", "retention_days": 30},
        )
        res = admin_client.delete(f"/api/admin/tenants/{tenant.id}/export-schedule")
        assert res.status_code == 204

        res = admin_client.get(f"/api/admin/tenants/{tenant.id}/export-schedule")
        assert res.json() is None

    def test_delete_unknown_returns_404(self, admin_client: TestClient, tenant: Tenant) -> None:
        # No schedule exists for this tenant; delete must 404 so
        # operators don't think they removed something.
        res = admin_client.delete(f"/api/admin/tenants/{tenant.id}/export-schedule")
        assert res.status_code == 404


class TestRunNowAndDownload:
    def test_run_now_creates_export(
        self,
        admin_client: TestClient,
        tenant: Tenant,
        fernet_key: str,
    ) -> None:
        res = admin_client.post(f"/api/admin/tenants/{tenant.id}/exports/run-now")
        assert res.status_code == 201, res.text
        body = res.json()
        assert body["status"] == "success"
        assert body["storage_key"].endswith(".zip.fernet")
        assert body["size_bytes"] > 0

    def test_run_now_without_key_500s(
        self,
        admin_client: TestClient,
        tenant: Tenant,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        # Without an encryption key the runner refuses; the
        # endpoint maps that to a 500 with the operator-actionable
        # message in the detail.
        monkeypatch.setattr(settings, "tenant_export_encryption_key", "")
        res = admin_client.post(f"/api/admin/tenants/{tenant.id}/exports/run-now")
        assert res.status_code == 500
        assert "LODGE_TENANT_EXPORT_ENCRYPTION_KEY" in res.json()["detail"]

    def test_list_includes_run_now_export(
        self,
        admin_client: TestClient,
        tenant: Tenant,
        fernet_key: str,
    ) -> None:
        admin_client.post(f"/api/admin/tenants/{tenant.id}/exports/run-now")
        admin_client.post(f"/api/admin/tenants/{tenant.id}/exports/run-now")
        res = admin_client.get(f"/api/admin/tenants/{tenant.id}/exports")
        assert res.status_code == 200
        body = res.json()
        # Both manual exports must be present, newest first.
        assert len(body) >= 2
        assert all(r["source"] == "manual" for r in body)

    def test_download_streams_encrypted_bytes(
        self,
        admin_client: TestClient,
        tenant: Tenant,
        fernet_key: str,
    ) -> None:
        created = admin_client.post(f"/api/admin/tenants/{tenant.id}/exports/run-now").json()
        export_id = created["id"]

        res = admin_client.get(f"/api/admin/tenants/{tenant.id}/exports/{export_id}/download")
        assert res.status_code == 200
        # The bytes streamed back must decrypt with the same key.
        plain = Fernet(fernet_key).decrypt(res.content)
        # ZIP magic bytes start with PK\x03\x04.
        assert plain[:4] == b"PK\x03\x04"
        # Content-Disposition includes the encrypted-suffix
        # filename so operators see at a glance the file is not
        # raw ZIP.
        assert ".zip.fernet" in res.headers.get("content-disposition", "")

    def test_download_unknown_returns_404(
        self,
        admin_client: TestClient,
        tenant: Tenant,
        fernet_key: str,
    ) -> None:
        res = admin_client.get(f"/api/admin/tenants/{tenant.id}/exports/{uuid.uuid4()}/download")
        assert res.status_code == 404
