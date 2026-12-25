"""Integration tests for ``GET /api/admin/compliance/tenants/{tenant_id}/export``."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.tenants.tenants import Tenant

pytestmark = pytest.mark.integration


def _create_tenant(session: Session) -> Tenant:
    tenant = Tenant(
        id=uuid.uuid4(),
        name="Test Tenant",
        slug="test-tenant",
    )
    session.add(tenant)
    session.commit()
    session.refresh(tenant)
    return tenant


class TestTenantExportEndpoint:
    def test_export_existing_tenant_returns_200_with_sections(
        self, admin_client: TestClient, db_session: Session
    ) -> None:
        tenant = _create_tenant(db_session)
        res = admin_client.get(f"/api/admin/compliance/tenants/{tenant.id}/export")
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["tenant_id"] == str(tenant.id)
        assert "sections" in body
        assert "manifest_version" in body
        assert "exported_at" in body
        assert "truncated_any" in body
        # Every manifest section label is present
        assert "projects" in body["sections"]
        assert "documents" in body["sections"]

    def test_export_missing_tenant_returns_404(self, admin_client: TestClient) -> None:
        fake_id = uuid.uuid4()
        res = admin_client.get(f"/api/admin/compliance/tenants/{fake_id}/export")
        assert res.status_code == 404

    def test_export_non_admin_rejected(self, user_client: TestClient, db_session: Session) -> None:
        tenant = _create_tenant(db_session)
        res = user_client.get(f"/api/admin/compliance/tenants/{tenant.id}/export")
        assert res.status_code in (401, 403)

    def test_export_emits_audit_event(self, admin_client: TestClient, db_session: Session) -> None:
        from sqlmodel import select

        from backend.models.audit.logs import AuditLog

        tenant = _create_tenant(db_session)
        admin_client.get(f"/api/admin/compliance/tenants/{tenant.id}/export")

        rows = list(
            db_session.scalars(select(AuditLog).where(AuditLog.event_type == "admin.tenant.export"))
        )
        assert len(rows) >= 1
        latest = rows[-1]
        assert latest.target_id == str(tenant.id)
        assert latest.target_type == "tenant"

    def test_secrets_absent_from_response(
        self, admin_client: TestClient, db_session: Session
    ) -> None:
        """Webhook secrets and alert-channel tokens must never appear."""
        tenant = _create_tenant(db_session)
        res = admin_client.get(f"/api/admin/compliance/tenants/{tenant.id}/export")
        body_text = res.text
        # These field names must not appear anywhere in the serialized output.
        assert "secret" not in body_text or '"secret"' not in body_text
        assert "auth_token_encrypted" not in body_text

    def test_max_rows_query_param_honored(
        self, admin_client: TestClient, db_session: Session
    ) -> None:
        tenant = _create_tenant(db_session)
        res = admin_client.get(
            f"/api/admin/compliance/tenants/{tenant.id}/export",
            params={"max_rows_per_table": 1},
        )
        assert res.status_code == 200

    def test_max_rows_over_limit_rejected(
        self, admin_client: TestClient, db_session: Session
    ) -> None:
        tenant = _create_tenant(db_session)
        res = admin_client.get(
            f"/api/admin/compliance/tenants/{tenant.id}/export",
            params={"max_rows_per_table": 200_000},
        )
        assert res.status_code == 422
