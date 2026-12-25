"""Tenant export + hard-delete integration tests."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel

from backend.models.base import utcnow
from backend.models.tenants.secrets import TenantSecret
from backend.models.tenants.tenants import Tenant
from backend.modules.tenants.lifecycle import (
    TenantNotPurgeableError,
    export_tenant_data,
    purge_tenant,
)
from backend.modules.tenants.secrets import set_secret
from backend.modules.tenants.service import (
    create_tenant,
    set_tenant_status,
)
from backend.modules.tenants.settings import TenantSettings, update_settings

pytestmark = pytest.mark.integration


def _two_tenants(session: Session) -> tuple[Tenant, Tenant]:
    a = create_tenant(session, name="Lifecycle A", slug="lc-a")
    b = create_tenant(session, name="Lifecycle B", slug="lc-b")
    session.commit()
    return a, b


def _deleted_and_claimed(session: Session, tenant_id: uuid.UUID) -> None:
    """Soft-delete the tenant and claim its purge, as ``purge_organization`` does."""
    set_tenant_status(session, tenant_id, "deleted")
    tenant = session.get(Tenant, tenant_id)
    assert tenant is not None
    tenant.purge_claimed_at = utcnow()
    session.add(tenant)
    session.commit()


# ---------------------------------------------------------------------------
# export_tenant_data
# ---------------------------------------------------------------------------


class TestExportService:
    def test_export_includes_tenant_row(self, db_session: Session, redis_client) -> None:  # noqa: ARG002
        a, _ = _two_tenants(db_session)
        bundle = export_tenant_data(db_session, a.id)
        assert bundle.tenant_id == str(a.id)
        # Every export starts with the tenants table block.
        first = bundle.tables[0]
        assert first.table == "tenants"
        assert first.row_count == 1
        assert first.rows[0]["id"] == str(a.id)
        assert first.rows[0]["slug"] == "lc-a"

    def test_export_includes_tenant_scoped_rows(self, db_session: Session, redis_client) -> None:  # noqa: ARG002
        a, _ = _two_tenants(db_session)
        set_secret(db_session, tenant_id=a.id, key="oidc.client", value="x")
        update_settings(
            db_session,
            a.id,
            settings=TenantSettings(max_users=5),
        )
        db_session.commit()

        bundle = export_tenant_data(db_session, a.id)
        by_table = {t.table: t for t in bundle.tables}
        assert "tenant_secrets" in by_table
        assert by_table["tenant_secrets"].row_count == 1
        # The secret's key field round-tripped (ciphertext is in
        # the row payload — the export is intentionally a full
        # JSON dump, including ciphertext, because operators need
        # the full data to restore from a bundle).
        assert by_table["tenant_secrets"].rows[0]["key"] == "oidc.client"

    def test_export_isolation_between_tenants(self, db_session: Session, redis_client) -> None:  # noqa: ARG002
        a, b = _two_tenants(db_session)
        set_secret(db_session, tenant_id=a.id, key="only.a", value="x")
        set_secret(db_session, tenant_id=b.id, key="only.b", value="x")
        db_session.commit()

        bundle_a = export_tenant_data(db_session, a.id)
        bundle_b = export_tenant_data(db_session, b.id)

        a_secrets = next(t for t in bundle_a.tables if t.table == "tenant_secrets")
        b_secrets = next(t for t in bundle_b.tables if t.table == "tenant_secrets")
        assert {r["key"] for r in a_secrets.rows} == {"only.a"}
        assert {r["key"] for r in b_secrets.rows} == {"only.b"}

    def test_export_truncates_per_table(self, db_session: Session, redis_client) -> None:  # noqa: ARG002
        a, _ = _two_tenants(db_session)
        # Stuff 5 secrets, cap at 3 → truncated=True, row_count=3.
        for i in range(5):
            set_secret(
                db_session,
                tenant_id=a.id,
                key=f"k{i}.test",
                value="x",
            )
        db_session.commit()

        bundle = export_tenant_data(db_session, a.id, max_rows_per_table=3)
        secrets = next(t for t in bundle.tables if t.table == "tenant_secrets")
        assert secrets.truncated is True
        assert secrets.row_count == 3

    def test_export_unknown_tenant_returns_empty_shape(
        self, db_session: Session, redis_client
    ) -> None:  # noqa: ARG002
        # Empty-but-shaped bundle — the tenants block has 0 rows.
        bundle = export_tenant_data(db_session, uuid.uuid4())
        first = bundle.tables[0]
        assert first.table == "tenants"
        assert first.row_count == 0


# ---------------------------------------------------------------------------
# purge_tenant
# ---------------------------------------------------------------------------


class TestPurgeService:
    def test_purge_requires_soft_deleted_status(self, db_session: Session, redis_client) -> None:  # noqa: ARG002
        a, _ = _two_tenants(db_session)
        # Active → reject.
        with pytest.raises(TenantNotPurgeableError) as exc_info:
            purge_tenant(db_session, a.id)
        assert "must be 'deleted'" in str(exc_info.value)
        # Suspended → still reject.
        set_tenant_status(db_session, a.id, "suspended")
        db_session.commit()
        with pytest.raises(TenantNotPurgeableError):
            purge_tenant(db_session, a.id)

    def test_purge_unknown_tenant_rejected(self, db_session: Session, redis_client) -> None:  # noqa: ARG002
        with pytest.raises(TenantNotPurgeableError) as exc_info:
            purge_tenant(db_session, uuid.uuid4())
        assert "not found" in str(exc_info.value)

    def test_purge_deletes_tenant_scoped_rows(self, db_session: Session, redis_client) -> None:  # noqa: ARG002
        a, _ = _two_tenants(db_session)
        set_secret(db_session, tenant_id=a.id, key="will.die", value="x")
        db_session.commit()
        _deleted_and_claimed(db_session, a.id)

        result = purge_tenant(db_session, a.id)
        db_session.commit()

        assert result.tenant_id == str(a.id)
        assert result.deleted_per_table.get("tenant_secrets") == 1
        # Tenant row gone.
        assert db_session.get(Tenant, a.id) is None
        # Secret row gone.
        from sqlalchemy import select as sa_select

        remaining = db_session.execute(
            sa_select(TenantSecret).where(TenantSecret.tenant_id == a.id)
        ).all()
        assert remaining == []

    def test_purge_isolation_between_tenants(self, db_session: Session, redis_client) -> None:  # noqa: ARG002
        # Critical regression: purging A must NOT delete B's data.
        a, b = _two_tenants(db_session)
        set_secret(db_session, tenant_id=a.id, key="a.key", value="x")
        set_secret(db_session, tenant_id=b.id, key="b.key", value="x")
        db_session.commit()
        _deleted_and_claimed(db_session, a.id)

        purge_tenant(db_session, a.id)
        db_session.commit()

        # B's tenant row + secret survive.
        assert db_session.get(Tenant, b.id) is not None
        from sqlalchemy import select as sa_select

        b_secrets = db_session.execute(
            sa_select(TenantSecret).where(TenantSecret.tenant_id == b.id)
        ).all()
        assert len(b_secrets) == 1

    def test_purge_emits_audit_event_with_unscoped_tenant_id(
        self, db_session: Session, redis_client
    ) -> None:  # noqa: ARG002
        # The audit event row MUST have tenant_id=NULL (not the
        # purge target's id) so the purge walk doesn't delete its
        # own audit trail. Pinned regression.

        a, _ = _two_tenants(db_session)
        _deleted_and_claimed(db_session, a.id)

        purge_tenant(db_session, a.id)
        db_session.commit()

        # Find the tenant.purged event.
        stmt = (
            SQLModel.metadata.tables["domain_events"]
            .select()
            .where(SQLModel.metadata.tables["domain_events"].c.verb == "tenant.purged")
        )
        rows = db_session.execute(stmt).all()
        # Other tests' committed purges share the table, so pick this one's.
        [event] = [r._mapping for r in rows if r._mapping["payload"]["tenant_id"] == str(a.id)]
        # The audit event survives the purge.
        assert event["tenant_id"] is None

    def test_purge_keeps_hash_chained_audit_rows(self, db_session: Session, redis_client) -> None:  # noqa: ARG002
        # Deleting a tenant's audit rows would break the cross-tenant hash chain
        # and report it as tampered. The rows must survive.
        from sqlalchemy import select as sa_select

        from backend.core.middleware.tenant_context import tenant_scope
        from backend.core.ops.audit_chain import verify_chain
        from backend.core.ops.audit_log import record_event
        from backend.models.audit.logs import AuditLog

        a, b = _two_tenants(db_session)
        record_event(session=db_session, event_type="lifecycle.before", required=True)
        with tenant_scope(a.id):
            record_event(session=db_session, event_type="lifecycle.tenant_a", required=True)
        with tenant_scope(b.id):
            record_event(session=db_session, event_type="lifecycle.tenant_b", required=True)
        assert verify_chain(db_session).ok is True
        _deleted_and_claimed(db_session, a.id)

        result = purge_tenant(db_session, a.id)
        db_session.commit()

        assert "audit_log" not in result.deleted_per_table
        assert result.retained_per_table.get("audit_log", 0) >= 1
        kept = (
            db_session.execute(sa_select(AuditLog.event_type).where(AuditLog.tenant_id == a.id))
            .scalars()
            .all()
        )
        assert "lifecycle.tenant_a" in kept
        assert verify_chain(db_session).ok is True


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


class TestEndpoints:
    def _create_via_api(self, admin_client: TestClient, slug: str = "lc-endpoint") -> str:
        res = admin_client.post(
            "/api/admin/tenants",
            json={"name": "Endpoint Tenant", "slug": slug},
        )
        assert res.status_code == 201, res.text
        return res.json()["id"]

    def test_export_returns_bundle(
        self,
        admin_client: TestClient,
        async_redis,
    ) -> None:
        tid = self._create_via_api(admin_client, "ep-export")
        res = admin_client.get(f"/api/admin/tenants/{tid}/export")
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["tenant_id"] == tid
        assert isinstance(body["tables"], list)
        assert any(t["table"] == "tenants" for t in body["tables"])

    def test_export_emits_audit_event(
        self,
        admin_client: TestClient,
        db_session: Session,
        async_redis,
    ) -> None:
        # /security regression: every export MUST leave an audit
        # trail. Without it, a malicious admin could exfiltrate
        # every row of a tenant via GET /export with zero record.
        tid = self._create_via_api(admin_client, "ep-audit")
        admin_client.get(f"/api/admin/tenants/{tid}/export")
        events_table = SQLModel.metadata.tables["domain_events"]
        stmt = events_table.select().where(events_table.c.verb == "tenant.exported")
        rows = db_session.execute(stmt).all()
        matching = [row for row in rows if row._mapping["payload"]["tenant_id"] == tid]
        assert matching, "No tenant.exported event emitted — export endpoint must audit."
        # The audit event itself is unscoped (tenant_id=None) so a
        # subsequent purge of the same tenant doesn't delete the
        # audit trail.
        for row in matching:
            assert row._mapping["tenant_id"] is None

    def test_purge_requires_soft_delete_first(
        self,
        admin_client: TestClient,
        async_redis,
    ) -> None:
        tid = self._create_via_api(admin_client, "ep-purge-active")
        res = admin_client.post(f"/api/admin/tenants/{tid}/purge")
        # Active → 409.
        assert res.status_code == 409, res.text

    def test_purge_after_soft_delete_succeeds(
        self,
        admin_client: TestClient,
        async_redis,
        session_factory,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        # The purge lists the tenant's stored files through metering, whose
        # control sessions must see the tenant this test wrote.
        for owner in ("metering.operation", "object_storage.capacity"):
            monkeypatch.setattr(f"backend.modules.{owner}.get_control_session", session_factory)
        tid = self._create_via_api(admin_client, "ep-purge-ok")
        # Soft-delete via the existing DELETE endpoint.
        admin_client.delete(f"/api/admin/tenants/{tid}")
        res = admin_client.post(f"/api/admin/tenants/{tid}/purge")
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["tenant_id"] == tid
        # And a follow-up GET on the tenant itself is now 404.
        check = admin_client.get(f"/api/admin/tenants/{tid}")
        assert check.status_code == 404

    def test_purge_unknown_tenant_404(
        self,
        admin_client: TestClient,
        async_redis,
    ) -> None:
        bogus = uuid.uuid4()
        res = admin_client.post(f"/api/admin/tenants/{bogus}/purge")
        assert res.status_code == 404

    def test_endpoints_admin_only(
        self,
        user_client: TestClient,
        db_session: Session,
        async_redis,
    ) -> None:
        # Seed via session, hit via user_client. (admin_client +
        # user_client share the underlying TestClient — mixing
        # them clobbers headers; same pattern as elsewhere in this suite.)
        tenant = create_tenant(db_session, name="Perm L", slug="perm-lc")
        db_session.commit()
        res = user_client.get(f"/api/admin/tenants/{tenant.id}/export")
        assert res.status_code in (401, 403)
        res = user_client.post(f"/api/admin/tenants/{tenant.id}/purge")
        assert res.status_code in (401, 403)
