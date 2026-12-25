"""Integration tests for ``POST /api/admin/backups/{filename}/verify``."""

from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlmodel import select

from backend.core.ops.backup import BackupVerifyResult

pytestmark = pytest.mark.integration

_VERIFIED_AT = datetime(2026, 1, 1, 4, 0, 0, tzinfo=timezone.utc)
_VALID_RESULT = BackupVerifyResult(
    filename="lodge-20260101-030000.dump",
    valid=True,
    object_count=42,
    error=None,
    verified_at=_VERIFIED_AT,
)
_INVALID_RESULT = BackupVerifyResult(
    filename="lodge-20260101-030000.dump",
    valid=False,
    object_count=None,
    error="pg_restore: error: invalid magic number",
    verified_at=_VERIFIED_AT,
)


class TestVerifyEndpoint:
    def test_valid_dump_returns_200_with_valid_true(self, admin_client: TestClient) -> None:
        with patch(
            "backend.api.admin_backups.backup_ops.verify_backup",
            return_value=_VALID_RESULT,
        ):
            res = admin_client.post("/api/admin/backups/lodge-20260101-030000.dump/verify")

        assert res.status_code == 200, res.text
        body = res.json()
        assert body["valid"] is True
        assert body["object_count"] == 42
        assert body["error"] is None
        assert body["filename"] == "lodge-20260101-030000.dump"
        assert "verified_at" in body

    def test_corrupt_dump_returns_200_with_valid_false(self, admin_client: TestClient) -> None:
        with patch(
            "backend.api.admin_backups.backup_ops.verify_backup",
            return_value=_INVALID_RESULT,
        ):
            res = admin_client.post("/api/admin/backups/lodge-20260101-030000.dump/verify")

        assert res.status_code == 200, res.text
        body = res.json()
        assert body["valid"] is False
        assert body["object_count"] is None
        assert "magic number" in body["error"]

    def test_missing_file_returns_404(self, admin_client: TestClient) -> None:
        with patch(
            "backend.api.admin_backups.backup_ops.verify_backup",
            side_effect=FileNotFoundError("Backup not found: lodge-missing.dump"),
        ):
            res = admin_client.post("/api/admin/backups/lodge-missing.dump/verify")

        assert res.status_code == 404

    def test_invalid_filename_returns_400(self, admin_client: TestClient) -> None:
        # Wrong extension (.tar instead of .dump) — hits the endpoint but
        # backup_ops.verify_backup raises ValueError which maps to 400.
        with patch(
            "backend.api.admin_backups.backup_ops.verify_backup",
            side_effect=ValueError("Backup filenames must end with .dump"),
        ):
            res = admin_client.post("/api/admin/backups/lodge-20260101.tar/verify")

        assert res.status_code == 400

    def test_non_admin_rejected(self, user_client: TestClient) -> None:
        res = user_client.post("/api/admin/backups/lodge-20260101-030000.dump/verify")
        assert res.status_code in (401, 403)

    def test_verify_emits_audit_event_on_success(
        self, admin_client: TestClient, db_session
    ) -> None:
        from sqlmodel import select

        from backend.models.audit.logs import AuditLog

        with patch(
            "backend.api.admin_backups.backup_ops.verify_backup",
            return_value=_VALID_RESULT,
        ):
            admin_client.post("/api/admin/backups/lodge-20260101-030000.dump/verify")

        rows = list(
            db_session.scalars(select(AuditLog).where(AuditLog.event_type == "backup.verify"))
        )
        assert len(rows) >= 1
        latest = rows[-1]
        assert latest.outcome == "success"
        assert latest.details["valid"] is True
        assert latest.details["object_count"] == 42

    def test_verify_emits_audit_event_on_failure(
        self, admin_client: TestClient, db_session
    ) -> None:
        from backend.models.audit.logs import AuditLog

        with patch(
            "backend.api.admin_backups.backup_ops.verify_backup",
            return_value=_INVALID_RESULT,
        ):
            admin_client.post("/api/admin/backups/lodge-20260101-030000.dump/verify")

        rows = list(
            db_session.scalars(select(AuditLog).where(AuditLog.event_type == "backup.verify"))
        )
        # find the failure row
        failure_rows = [r for r in rows if r.outcome == "failure"]
        assert len(failure_rows) >= 1
        latest = failure_rows[-1]
        assert latest.details["valid"] is False
        assert "magic number" in latest.details.get("error", "")
