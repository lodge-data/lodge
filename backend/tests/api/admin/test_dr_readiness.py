"""Integration tests for ``GET /api/admin/backups/dr-readiness``."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.ops.backup import BackupInfo

pytestmark = pytest.mark.integration

_LIST_BACKUPS = "backend.api.admin_backups.backup_ops.list_backups"
_DATETIME = "backend.api.admin_backups.datetime"

_NOW = datetime(2026, 4, 28, 12, 0, 0, tzinfo=timezone.utc)
_FRESH_BACKUP = BackupInfo(
    filename="lodge-20260428-030000.dump",
    size_bytes=1024,
    created_at=_NOW - timedelta(hours=9),
)
_STALE_BACKUP = BackupInfo(
    filename="lodge-20260427-030000.dump",
    size_bytes=1024,
    created_at=_NOW - timedelta(hours=33),
)


def _seed_verify_event(session: Session, *, passed: bool) -> None:
    from backend.core.ops.audit_log import record_event

    record_event(
        session=session,
        event_type="backup.verify",
        outcome="success" if passed else "failure",
        actor=None,
        actor_email="scheduler",
        target_type="backup",
        target_id="lodge-20260428-030000.dump",
        details={"valid": passed, "object_count": 42 if passed else None},
    )
    session.commit()


class TestDRReadiness:
    def test_ready_when_backup_and_verify_pass(
        self, admin_client: TestClient, db_session: Session
    ) -> None:
        _seed_verify_event(db_session, passed=True)
        with (
            patch(_LIST_BACKUPS, return_value=[_FRESH_BACKUP]),
            patch(_DATETIME) as mock_dt,
        ):
            # Mock datetime.now(...) → _NOW; leave timezone accessible.
            mock_dt.now.return_value = _NOW
            mock_dt.timezone = timezone
            res = admin_client.get("/api/admin/backups/dr-readiness")

        assert res.status_code == 200, res.text
        body = res.json()
        assert body["ready"] is True
        assert body["backup_count"] == 1
        assert body["backup_schedule_enabled"] is True
        assert body["most_recent_verify_passed"] is True
        assert body["notes"] == []

    def test_not_ready_when_no_backups(self, admin_client: TestClient) -> None:
        with patch(_LIST_BACKUPS, return_value=[]):
            res = admin_client.get("/api/admin/backups/dr-readiness")

        assert res.status_code == 200
        body = res.json()
        assert body["ready"] is False
        assert body["backup_count"] == 0
        assert any("No backup files" in n for n in body["notes"])

    def test_not_ready_when_backup_stale(
        self, admin_client: TestClient, db_session: Session
    ) -> None:
        _seed_verify_event(db_session, passed=True)
        with (
            patch(_LIST_BACKUPS, return_value=[_STALE_BACKUP]),
            patch(_DATETIME) as mock_dt,
        ):
            mock_dt.now.return_value = _NOW
            mock_dt.timezone = timezone
            res = admin_client.get(
                "/api/admin/backups/dr-readiness",
                params={"max_backup_age_hours": 26},
            )

        assert res.status_code == 200
        body = res.json()
        assert body["ready"] is False
        assert any("old" in n for n in body["notes"])

    @pytest.mark.parametrize(
        ("age", "ready"), [(timedelta(hours=33), True), (timedelta(days=8), False)]
    )
    def test_default_age_limit_follows_the_weekly_schedule(
        self, admin_client: TestClient, db_session: Session, age: timedelta, ready: bool
    ) -> None:
        _seed_verify_event(db_session, passed=True)
        backup = BackupInfo(
            filename="lodge-20260420-030000.dump", size_bytes=1024, created_at=_NOW - age
        )
        with (
            patch(_LIST_BACKUPS, return_value=[backup]),
            patch(_DATETIME) as mock_dt,
        ):
            mock_dt.now.return_value = _NOW
            mock_dt.timezone = timezone
            res = admin_client.get("/api/admin/backups/dr-readiness")

        assert res.status_code == 200, res.text
        assert res.json()["ready"] is ready

    def test_not_ready_when_verify_failed(
        self, admin_client: TestClient, db_session: Session
    ) -> None:
        _seed_verify_event(db_session, passed=False)
        with (
            patch(_LIST_BACKUPS, return_value=[_FRESH_BACKUP]),
            patch(_DATETIME) as mock_dt,
        ):
            mock_dt.now.return_value = _NOW
            mock_dt.timezone = timezone
            res = admin_client.get("/api/admin/backups/dr-readiness")

        assert res.status_code == 200
        body = res.json()
        assert body["ready"] is False
        assert body["most_recent_verify_passed"] is False
        assert any("failed" in n.lower() for n in body["notes"])

    def test_not_ready_when_no_verify_events(self, admin_client: TestClient) -> None:
        with patch(_LIST_BACKUPS, return_value=[_FRESH_BACKUP]):
            res = admin_client.get("/api/admin/backups/dr-readiness")

        assert res.status_code == 200
        body = res.json()
        assert body["ready"] is False
        assert body["most_recent_verify_passed"] is None
        assert any("No backup verification" in n for n in body["notes"])

    def test_non_admin_rejected(self, user_client: TestClient) -> None:
        res = user_client.get("/api/admin/backups/dr-readiness")
        assert res.status_code in (401, 403)

    def test_response_shape_complete(self, admin_client: TestClient) -> None:
        with patch(_LIST_BACKUPS, return_value=[]):
            res = admin_client.get("/api/admin/backups/dr-readiness")

        body = res.json()
        expected_keys = {
            "ready",
            "backup_schedule_enabled",
            "backup_verify_enabled",
            "backup_count",
            "most_recent_backup_age_hours",
            "most_recent_verified_at",
            "most_recent_verify_passed",
            "retention_count",
            "notes",
        }
        assert set(body.keys()) == expected_keys
