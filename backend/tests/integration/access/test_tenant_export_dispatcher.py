"""Integration tests for the scheduled tenant export dispatcher."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from cryptography.fernet import Fernet
from sqlmodel import Session, select

from backend.config import settings
from backend.core.ops.tasks.compliance.tenant_export import (
    _is_due,
    run_scheduled_tenant_exports,
)
from backend.models.tenants.export_schedules import TenantExportSchedule
from backend.models.tenants.exports import TenantExport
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
        name=f"Dispatch Test {uuid.uuid4().hex[:6]}",
        slug=f"dispatch-test-{uuid.uuid4().hex[:6]}",
        status="active",
    )
    db_session.add(t)
    db_session.commit()
    db_session.refresh(t)
    return t


class TestIsDue:
    def test_never_run_is_due(self):
        # No previous fire — the dispatcher fires on first eligible
        # tick rather than waiting for the cron's next slot.
        assert _is_due("0 4 * * *", None, datetime.now(timezone.utc)) is True

    def test_recently_run_is_not_due(self):
        now = datetime(2026, 9, 28, 12, 30, tzinfo=timezone.utc)
        last = now - timedelta(minutes=5)
        # No daily cron boundary falls between the last run and now.
        assert _is_due("0 4 * * *", last, now) is False

    def test_long_overdue_is_due(self):
        now = datetime.now(timezone.utc)
        last = now - timedelta(days=2)
        assert _is_due("0 4 * * *", last, now) is True

    def test_invalid_cron_is_not_due(self):
        # A bad cron string shouldn't crash the dispatcher; the
        # tick logs and skips that schedule.
        assert _is_due("not a cron", None, datetime.now(timezone.utc)) is False


class TestRunScheduledTenantExports:
    def test_disabled_schedule_does_not_fire(
        self, db_session: Session, tenant: Tenant, fernet_key: str
    ) -> None:
        sched = TenantExportSchedule(
            tenant_id=tenant.id,
            enabled=False,
            cron="0 4 * * *",
            retention_days=7,
        )
        db_session.add(sched)
        db_session.commit()

        run_scheduled_tenant_exports(db_session)

        # No export rows for this tenant.
        rows = db_session.scalars(
            select(TenantExport).where(TenantExport.tenant_id == tenant.id)
        ).all()
        assert len(rows) == 0

    def test_due_schedule_fires_and_advances_last_run(
        self, db_session: Session, tenant: Tenant, fernet_key: str
    ) -> None:
        sched = TenantExportSchedule(
            tenant_id=tenant.id,
            enabled=True,
            cron="0 4 * * *",
            retention_days=7,
            last_run_at=None,  # never-run; first tick should fire
        )
        db_session.add(sched)
        db_session.commit()

        run_scheduled_tenant_exports(db_session)

        # Schedule's last_run_at must be advanced.
        db_session.expire_all()
        refreshed = db_session.get(TenantExportSchedule, sched.id)
        assert refreshed is not None
        assert refreshed.last_run_at is not None

        # And exactly one export row for this tenant.
        rows = db_session.scalars(
            select(TenantExport).where(TenantExport.tenant_id == tenant.id)
        ).all()
        assert len(rows) == 1
        assert rows[0].source == "scheduled"

    def test_missing_key_skips_quietly(
        self,
        db_session: Session,
        tenant: Tenant,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        # Without a key the dispatcher logs + bails. No row
        # should be inserted (the runner would raise before any
        # write, but the dispatcher's pre-check catches it
        # earlier so we don't even start the iteration).
        monkeypatch.setattr(settings, "tenant_export_encryption_key", "")

        sched = TenantExportSchedule(
            tenant_id=tenant.id,
            enabled=True,
            cron="0 4 * * *",
            retention_days=7,
        )
        db_session.add(sched)
        db_session.commit()

        run_scheduled_tenant_exports(db_session)

        rows = db_session.scalars(
            select(TenantExport).where(TenantExport.tenant_id == tenant.id)
        ).all()
        assert len(rows) == 0
