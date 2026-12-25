"""Integration tests for GET /admin/tenants/{id}/export-archive."""

from __future__ import annotations

import io
import json
import uuid
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.tenants.tenants import Tenant

pytestmark = pytest.mark.integration


def _seed_tenant(db_session: Session, *, name: str = "Export Test") -> Tenant:
    t = Tenant(
        id=uuid.uuid4(),
        name=name,
        slug=name.lower().replace(" ", "-") + "-" + uuid.uuid4().hex[:6],
        status="active",
    )
    db_session.add(t)
    db_session.commit()
    db_session.refresh(t)
    return t


class TestTenantExportArchive:
    def test_returns_zip(self, admin_client: TestClient, db_session: Session) -> None:
        tenant = _seed_tenant(db_session)
        res = admin_client.get(f"/api/admin/tenants/{tenant.id}/export-archive")
        assert res.status_code == 200
        assert res.headers["content-type"] == "application/zip"
        assert "attachment" in res.headers.get("content-disposition", "")

    def test_zip_contains_manifest(self, admin_client: TestClient, db_session: Session) -> None:
        tenant = _seed_tenant(db_session)
        res = admin_client.get(f"/api/admin/tenants/{tenant.id}/export-archive")
        assert res.status_code == 200
        with ZipFile(io.BytesIO(res.content)) as zf:
            names = zf.namelist()
            assert "manifest.json" in names
            manifest = json.loads(zf.read("manifest.json"))
            assert manifest["tenant_id"] == str(tenant.id)
            assert "generated_at" in manifest
            assert isinstance(manifest["tables"], list)

    def test_zip_contains_tenant_file(self, admin_client: TestClient, db_session: Session) -> None:
        tenant = _seed_tenant(db_session)
        res = admin_client.get(f"/api/admin/tenants/{tenant.id}/export-archive")
        assert res.status_code == 200
        with ZipFile(io.BytesIO(res.content)) as zf:
            assert "tenants.json" in zf.namelist()
            rows = json.loads(zf.read("tenants.json"))
            ids = [r["id"] for r in rows]
            assert str(tenant.id) in ids

    def test_manifest_table_count_matches_files(
        self, admin_client: TestClient, db_session: Session
    ) -> None:
        tenant = _seed_tenant(db_session)
        res = admin_client.get(f"/api/admin/tenants/{tenant.id}/export-archive")
        assert res.status_code == 200
        with ZipFile(io.BytesIO(res.content)) as zf:
            manifest = json.loads(zf.read("manifest.json"))
            # Every table listed in the manifest has a corresponding file.
            for entry in manifest["tables"]:
                assert f"{entry['name']}.json" in zf.namelist()

    def test_non_admin_rejected(self, user_client: TestClient) -> None:
        res = user_client.get(f"/api/admin/tenants/{uuid.uuid4()}/export-archive")
        assert res.status_code in (401, 403)

    def test_audit_event_emitted(self, admin_client: TestClient, db_session: Session) -> None:
        from sqlmodel import select

        from backend.models.events.domain_events import DomainEvent

        tenant = _seed_tenant(db_session)
        admin_client.get(f"/api/admin/tenants/{tenant.id}/export-archive")

        event = db_session.scalars(
            select(DomainEvent)
            .where(DomainEvent.verb == "tenant.archive.exported")
            .order_by(DomainEvent.emitted_at.desc())
            .limit(1)
        ).first()
        assert event is not None
        assert event.payload["tenant_id"] == str(tenant.id)
