"""Administrative disclosure stops when its durable audit cannot be recorded."""

import pytest
from sqlalchemy import text

from backend.core.ops.audit_log import AuditLogWriteError
from backend.models.tenants.tenants import Tenant

pytestmark = pytest.mark.integration


def _audit_failure(*args, **kwargs):
    raise RuntimeError("audit persistence unavailable")


@pytest.mark.parametrize("mode", ["user", "tenant"])
def test_compliance_export_requires_durable_audit(
    mode, admin_client, normal_user, db_session, monkeypatch
):
    target = normal_user.id
    if mode == "tenant":
        tenant = Tenant(name="Audit export", slug="audit-export")
        db_session.add(tenant)
        db_session.commit()
        target = tenant.id
    from backend.core.ops import audit_chain
    from backend.models.audit.logs import AuditLog

    advance = audit_chain.advance_chain_watermark
    event = "admin.gdpr.export" if mode == "user" else "admin.tenant.export"

    def fail_export_audit(session, row_hash):
        if any(isinstance(row, AuditLog) and row.event_type == event for row in session.new):
            raise RuntimeError("export audit persistence unavailable")
        advance(session, row_hash)

    monkeypatch.setattr(audit_chain, "advance_chain_watermark", fail_export_audit)
    with pytest.raises(AuditLogWriteError):
        admin_client.get(f"/api/admin/compliance/{mode}s/{target}/export")


@pytest.mark.parametrize("store", ["local", "s3"])
def test_backup_audit_failure_prevents_disclosure(store, admin_client, monkeypatch, tmp_path):
    path = tmp_path / "lodge-20260101-030000.dump"
    path.write_bytes(b"PGDMP")
    opened = []
    monkeypatch.setattr("backend.api.admin_backups.backup_ops.settings.backup_store", store)
    monkeypatch.setattr("backend.api.admin_backups.backup_ops.get_backup_path", lambda _: path)
    monkeypatch.setattr(
        "backend.api.admin_backups.backup_ops.open_backup_stream",
        lambda _: opened.append(True) or iter([b"PGDMP"]),
    )
    monkeypatch.setattr("backend.core.ops.audit_chain.advance_chain_watermark", _audit_failure)
    with pytest.raises(AuditLogWriteError):
        admin_client.get(f"/api/admin/backups/{path.name}/download")
    assert opened == []


def test_remote_backup_is_audited_before_open(admin_client, db_session, monkeypatch):
    filename = "lodge-20260101-030000.dump"
    monkeypatch.setattr("backend.api.admin_backups.backup_ops.settings.backup_store", "s3")

    def open_stream(name):
        assert name == filename
        assert (
            db_session.scalar(
                text(
                    "SELECT count(*) FROM audit_log WHERE event_type='backup.download' "
                    "AND target_id=:target AND row_hash IS NOT NULL"
                ),
                {"target": filename},
            )
            == 1
        )
        return iter([b"PGDMP"])

    monkeypatch.setattr("backend.api.admin_backups.backup_ops.open_backup_stream", open_stream)
    response = admin_client.get(f"/api/admin/backups/{filename}/download")
    assert response.status_code == 200
    assert response.content == b"PGDMP"


def test_non_admin_cannot_download_backup(user_client):
    assert (
        user_client.get("/api/admin/backups/lodge-20260101-030000.dump/download").status_code == 403
    )
