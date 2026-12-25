"""Integration tests for the encrypted tenant export runner."""

from __future__ import annotations

import io
import uuid
from datetime import datetime, timedelta, timezone
from zipfile import ZipFile

import pytest
from cryptography.fernet import Fernet
from sqlmodel import Session, select

from backend.config import Settings
from backend.models.tenants.exports import (
    SOURCE_MANUAL,
    SOURCE_SCHEDULED,
    STATUS_FAILURE,
    STATUS_SUCCESS,
    TenantExport,
)
from backend.models.tenants.tenants import Tenant
from backend.modules.tenants.export_runner import (
    TenantExportError,
    apply_retention,
    read_export_bytes,
    run_export,
)

pytestmark = pytest.mark.integration


def _settings_with_key(database_url: str, *, key: str | None) -> Settings:
    """Build a Settings overlay that has the test DB URL + an
    optional Fernet key. ``object_storage_backend`` defaults to
    ``"local"`` so the runner writes to an in-process tmp path."""
    return Settings(
        secret_key="x" * 32,
        database_url=database_url,
        tenant_export_encryption_key=key or "",
        object_storage_backend="local",
    )


@pytest.fixture
def tenant_for_export(db_session: Session) -> Tenant:
    """Insert a throwaway tenant we can export."""
    tenant = Tenant(
        name=f"L07 Test Tenant {uuid.uuid4().hex[:6]}",
        slug=f"l07-test-{uuid.uuid4().hex[:6]}",
        status="active",
    )
    db_session.add(tenant)
    db_session.commit()
    db_session.refresh(tenant)
    return tenant


# ---------------------------------------------------------------------------
# Encryption gate — the most important contract in the export runner
# ---------------------------------------------------------------------------


class TestEncryptionGate:
    def test_missing_key_refuses_to_run(
        self,
        db_session: Session,
        tenant_for_export: Tenant,
        database_url: str,
    ) -> None:
        # No key configured — runner must raise rather than write
        # an unencrypted blob anywhere. This is the security
        # contract the whole export runner turns on.
        cfg = _settings_with_key(database_url, key=None)
        with pytest.raises(TenantExportError):
            run_export(
                db_session,
                tenant_for_export.id,
                actor_user_id=None,
                source=SOURCE_MANUAL,
                settings=cfg,
            )

    def test_malformed_key_refuses_to_run(
        self,
        db_session: Session,
        tenant_for_export: Tenant,
        database_url: str,
    ) -> None:
        cfg = _settings_with_key(database_url, key="not-a-fernet-key")
        with pytest.raises(TenantExportError):
            run_export(
                db_session,
                tenant_for_export.id,
                actor_user_id=None,
                source=SOURCE_MANUAL,
                settings=cfg,
            )


# ---------------------------------------------------------------------------
# Happy path — bytes round-trip + decrypt
# ---------------------------------------------------------------------------


class TestRunExport:
    def test_full_round_trip(
        self,
        db_session: Session,
        tenant_for_export: Tenant,
        database_url: str,
    ) -> None:
        key = Fernet.generate_key().decode("ascii")
        cfg = _settings_with_key(database_url, key=key)

        row = run_export(
            db_session,
            tenant_for_export.id,
            actor_user_id=None,
            source=SOURCE_MANUAL,
            settings=cfg,
        )

        assert row.status == STATUS_SUCCESS
        assert row.storage_key is not None
        assert row.size_bytes is not None and row.size_bytes > 0
        assert row.encryption_key_fingerprint is not None
        assert row.finished_at is not None
        # storage_key should land under the tenant's prefix and
        # carry the .zip.fernet suffix so operators ls'ing the
        # bucket can see at a glance the bytes are encrypted.
        assert str(tenant_for_export.id) in row.storage_key
        assert row.storage_key.endswith(".zip.fernet")

        # Round-trip the encrypted bytes back out and decrypt to
        # confirm the encryption is reversible with the same key
        # and the contents are a valid ZIP.
        encrypted = read_export_bytes(row, settings=cfg)
        plain = Fernet(key).decrypt(encrypted)
        with ZipFile(io.BytesIO(plain)) as zf:
            names = zf.namelist()
            assert "manifest.json" in names
            # The exported bundle must include at least the
            # tenants table entry.
            assert "tenants.json" in names

    def test_invalid_source_rejected(
        self,
        db_session: Session,
        tenant_for_export: Tenant,
        database_url: str,
    ) -> None:
        cfg = _settings_with_key(database_url, key=Fernet.generate_key().decode("ascii"))
        with pytest.raises(TenantExportError):
            run_export(
                db_session,
                tenant_for_export.id,
                actor_user_id=None,
                source="invalid",
                settings=cfg,
            )

    def test_failure_records_row(
        self,
        db_session: Session,
        tenant_for_export: Tenant,
        database_url: str,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        # Make the object-storage put raise and confirm the row
        # transitions to failure with truncated error_text.
        import backend.modules.object_storage.factory as factory_mod

        cfg = _settings_with_key(database_url, key=Fernet.generate_key().decode("ascii"))

        original = factory_mod.get_object_storage

        class _BrokenBackend:
            def put(self, *a, **k):
                raise RuntimeError("simulated storage outage")

            def get(self, *a, **k):
                raise RuntimeError("not used in this test")

            def delete(self, *a, **k):
                pass

        def _broken_factory(settings=None):
            return _BrokenBackend()

        monkeypatch.setattr(factory_mod, "get_object_storage", _broken_factory)
        # The runner imports get_object_storage by name, so patch
        # the import site too.
        import backend.modules.tenants.export_runner as export_runner

        monkeypatch.setattr(export_runner, "get_object_storage", _broken_factory)
        try:
            row = run_export(
                db_session,
                tenant_for_export.id,
                actor_user_id=None,
                source=SOURCE_MANUAL,
                settings=cfg,
            )
        finally:
            monkeypatch.setattr(factory_mod, "get_object_storage", original)

        assert row.status == STATUS_FAILURE
        assert row.error_text is not None
        assert "RuntimeError" == row.error_text
        # Specifically: NO leakage of the underlying exception's
        # str() into the durable row. The simulated message is
        # logged via logger.exception but must NEVER reach the DB.
        assert "simulated storage outage" not in row.error_text


# ---------------------------------------------------------------------------
# Retention sweep — older exports are pruned, newer kept
# ---------------------------------------------------------------------------


class TestApplyRetention:
    def test_old_exports_deleted(
        self,
        db_session: Session,
        tenant_for_export: Tenant,
        database_url: str,
    ) -> None:
        key = Fernet.generate_key().decode("ascii")
        cfg = _settings_with_key(database_url, key=key)

        # Two real exports — one back-dated past the retention
        # window, one fresh. Only the back-dated one should be
        # collected.
        old = run_export(
            db_session,
            tenant_for_export.id,
            actor_user_id=None,
            source=SOURCE_SCHEDULED,
            settings=cfg,
        )
        new = run_export(
            db_session,
            tenant_for_export.id,
            actor_user_id=None,
            source=SOURCE_SCHEDULED,
            settings=cfg,
        )
        # Back-date the "old" row to 30 days ago.
        old.started_at = datetime.now(timezone.utc) - timedelta(days=30)
        db_session.add(old)
        db_session.commit()

        deleted = apply_retention(
            db_session,
            tenant_id=tenant_for_export.id,
            retention_days=7,
            settings=cfg,
        )

        assert old.id in deleted
        assert new.id not in deleted

        # Confirm the row is gone from the DB.
        remaining_ids = {
            r.id
            for r in db_session.scalars(
                select(TenantExport).where(TenantExport.tenant_id == tenant_for_export.id)
            ).all()
        }
        assert old.id not in remaining_ids
        assert new.id in remaining_ids

    def test_retention_days_must_be_positive(self, db_session: Session, database_url: str) -> None:
        cfg = _settings_with_key(database_url, key=Fernet.generate_key().decode("ascii"))
        with pytest.raises(ValueError):
            apply_retention(
                db_session,
                retention_days=0,
                settings=cfg,
            )
