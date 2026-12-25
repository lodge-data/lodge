"""Tests for ``GET/PUT /api/admin/backups/schedule``."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import col, select

from backend.config import settings

pytestmark = pytest.mark.integration


class TestGetSchedule:
    def test_returns_defaults_when_no_row_exists(self, admin_client: TestClient) -> None:
        # Fresh deployment — no DB row. Endpoint must return the
        # deployment defaults without 500-ing.
        res = admin_client.get("/api/admin/backups/schedule")
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["cron"] == settings.scheduled_backup_cron == "0 3 * * 0"
        assert body["retention_count"] == 7
        assert body["updated_at"] is None
        assert body["updated_by"] is None

    def test_returns_persisted_values_after_put(self, admin_client: TestClient) -> None:
        admin_client.put(
            "/api/admin/backups/schedule",
            json={"enabled": False, "cron": "0 2 * * 0", "retention_count": 3},
        )
        res = admin_client.get("/api/admin/backups/schedule")
        assert res.status_code == 200
        body = res.json()
        assert body["cron"] == "0 2 * * 0"
        assert body["retention_count"] == 3
        assert body["enabled"] is False


class TestPutSchedule:
    def test_creates_row_on_first_call(self, admin_client: TestClient) -> None:
        res = admin_client.put(
            "/api/admin/backups/schedule",
            json={"enabled": True, "cron": "30 1 * * *", "retention_count": 14},
        )
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["cron"] == "30 1 * * *"
        assert body["retention_count"] == 14
        assert body["enabled"] is True
        assert body["updated_at"] is not None
        assert body["updated_by"] is not None

    def test_second_put_updates_existing_row(self, admin_client: TestClient) -> None:
        admin_client.put(
            "/api/admin/backups/schedule",
            json={"enabled": True, "cron": "0 3 * * *", "retention_count": 7},
        )
        res = admin_client.put(
            "/api/admin/backups/schedule",
            json={"enabled": False, "cron": "0 5 * * *", "retention_count": 10},
        )
        assert res.status_code == 200
        assert res.json()["cron"] == "0 5 * * *"
        assert res.json()["retention_count"] == 10

    def test_validation_rejects_bad_cron_field_count(self, admin_client: TestClient) -> None:
        # 4-field cron expression — missing the weekday field.
        res = admin_client.put(
            "/api/admin/backups/schedule",
            json={"enabled": True, "cron": "0 3 * *", "retention_count": 7},
        )
        assert res.status_code == 400
        assert "5" in res.json()["detail"]

    def test_validation_rejects_retention_count_zero(self, admin_client: TestClient) -> None:
        res = admin_client.put(
            "/api/admin/backups/schedule",
            json={"enabled": True, "cron": "0 3 * * *", "retention_count": 0},
        )
        assert res.status_code == 422

    def test_validation_rejects_retention_count_over_limit(self, admin_client: TestClient) -> None:
        res = admin_client.put(
            "/api/admin/backups/schedule",
            json={"enabled": True, "cron": "0 3 * * *", "retention_count": 1001},
        )
        assert res.status_code == 422

    def test_non_admin_rejected(self, user_client: TestClient) -> None:
        res = user_client.put(
            "/api/admin/backups/schedule",
            json={"enabled": True, "cron": "0 3 * * *", "retention_count": 7},
        )
        assert res.status_code in (401, 403)

    def test_audit_event_emitted(self, admin_client: TestClient, db_session) -> None:
        from sqlmodel import select

        from backend.models.audit.logs import AuditLog

        before = len(
            list(
                db_session.scalars(
                    select(AuditLog).where(AuditLog.event_type == "backup.schedule.update")
                )
            )
        )
        admin_client.put(
            "/api/admin/backups/schedule",
            json={"enabled": True, "cron": "0 4 * * *", "retention_count": 5},
        )
        after = list(
            db_session.scalars(
                select(AuditLog).where(AuditLog.event_type == "backup.schedule.update")
            )
        )
        assert len(after) == before + 1
        assert after[-1].details["retention_count"] == 5


class TestGlobalRowWithAForeignKey:
    """A global row this API did not create is still the row in force.

    ``SCHEDULE_ROW_ID`` is the key the API writes, but uniqueness is enforced
    on ``tenant_id`` with NULLS NOT DISTINCT. A global row created by any
    other path carries its own id. Resolving on the sentinel then missed it
    entirely: the read reported the hard-coded defaults while the scheduler
    used the stored value, and the write tried to insert a second global row
    and died on the constraint.
    """

    def _insert_foreign_global_row(self, db_session, retention: int) -> uuid.UUID:
        from backend.models.operations.backup_schedules import (
            SCHEDULE_ROW_ID,
            BackupScheduleConfig,
        )

        row_id = uuid.uuid4()
        assert row_id != SCHEDULE_ROW_ID
        db_session.add(
            BackupScheduleConfig(
                id=row_id,
                tenant_id=None,
                enabled=True,
                cron="0 3 * * *",
                retention_count=retention,
            )
        )
        db_session.commit()
        return row_id

    def test_get_reports_the_stored_row_not_the_defaults(
        self, admin_client: TestClient, db_session
    ) -> None:
        self._insert_foreign_global_row(db_session, retention=5)
        res = admin_client.get("/api/admin/backups/schedule")
        assert res.status_code == 200, res.text
        assert res.json()["retention_count"] == 5

    def test_put_updates_that_row_instead_of_failing(
        self, admin_client: TestClient, db_session
    ) -> None:
        from backend.models.operations.backup_schedules import BackupScheduleConfig

        row_id = self._insert_foreign_global_row(db_session, retention=5)
        res = admin_client.put(
            "/api/admin/backups/schedule",
            json={"enabled": True, "cron": "0 3 * * *", "retention_count": 3},
        )
        assert res.status_code == 200, res.text
        assert res.json()["retention_count"] == 3

        # Still exactly one global row, and it is the original one.
        db_session.expire_all()
        rows = db_session.scalars(
            select(BackupScheduleConfig).where(col(BackupScheduleConfig.tenant_id).is_(None))
        ).all()
        assert [r.id for r in rows] == [row_id]
        assert rows[0].retention_count == 3
