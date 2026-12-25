"""Integration tests for the WAL-G admin endpoints.

The wal-g binary itself is mocked at the subprocess boundary so
these tests run without it installed. The DB side (row insert,
finalize, listing, the running-backup race guard) is exercised
end-to-end against the real test Postgres.
"""

from __future__ import annotations

import subprocess
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.models.audit.logs import AuditLog
from backend.models.operations.walg_base_backups import (
    SOURCE_MANUAL,
    STATUS_RUNNING,
    STATUS_SUCCESS,
    WalgBaseBackup,
)

pytestmark = pytest.mark.integration


def _proc(returncode: int = 0, stdout: str = "", stderr: str = ""):
    return subprocess.CompletedProcess(
        args=["wal-g"],
        returncode=returncode,
        stdout=stdout,
        stderr=stderr,
    )


class TestStatusEndpoint:
    def test_unauthenticated_rejected(self, client: TestClient) -> None:
        res = client.get("/api/admin/dr/walg/status")
        assert res.status_code in (401, 403)

    def test_non_admin_rejected(self, user_client: TestClient) -> None:
        res = user_client.get("/api/admin/dr/walg/status")
        assert res.status_code == 403

    def test_returns_installed_false_when_binary_missing(self, admin_client: TestClient) -> None:
        with patch("backend.core.ops.wal_g.subprocess.run", side_effect=FileNotFoundError()):
            res = admin_client.get("/api/admin/dr/walg/status")
        assert res.status_code == 200
        body = res.json()
        assert body["installed"] is False
        assert body["version"] is None
        assert body["error"] is not None

    def test_returns_version_when_binary_present(self, admin_client: TestClient) -> None:
        with patch(
            "backend.core.ops.wal_g.subprocess.run",
            return_value=_proc(stdout="wal-g version v3.0.0\n"),
        ):
            res = admin_client.get("/api/admin/dr/walg/status")
        body = res.json()
        assert body["installed"] is True
        assert body["version"] == "wal-g version v3.0.0"


class TestListEndpoint:
    def test_empty_when_no_runs_recorded(self, admin_client: TestClient) -> None:
        # The remote listing wal-g call is also mocked to FileNotFound
        # so we don't try to invoke a real binary. Without runs in the
        # DB and no archive entries, both arrays come back empty.
        with patch("backend.core.ops.wal_g.subprocess.run", side_effect=FileNotFoundError()):
            res = admin_client.get("/api/admin/dr/walg/base-backups")
        assert res.status_code == 200
        body = res.json()
        assert body["runs"] == []
        assert body["archive"] == []

    def test_recorded_run_appears_in_listing(
        self,
        admin_client: TestClient,
        db_session: Session,
    ) -> None:
        from datetime import datetime, timezone

        row = WalgBaseBackup(
            status=STATUS_SUCCESS,
            backup_name="base_test_run",
            size_bytes=12345,
            source=SOURCE_MANUAL,
            started_at=datetime.now(timezone.utc),
            finished_at=datetime.now(timezone.utc),
        )
        db_session.add(row)
        db_session.commit()
        with patch("backend.core.ops.wal_g.subprocess.run", side_effect=FileNotFoundError()):
            res = admin_client.get("/api/admin/dr/walg/base-backups")
        body = res.json()
        names = [r["backup_name"] for r in body["runs"]]
        assert "base_test_run" in names

    def test_archive_passthrough_from_walg(self, admin_client: TestClient) -> None:
        sample = (
            '[{"backup_name":"base_A","time":"2026-05-02T01:00:00Z",'
            '"wal_file_name":"000000010000000000000001"}]'
        )
        with patch(
            "backend.core.ops.wal_g.subprocess.run",
            return_value=_proc(stdout=sample),
        ):
            res = admin_client.get("/api/admin/dr/walg/base-backups")
        body = res.json()
        assert len(body["archive"]) == 1
        assert body["archive"][0]["backup_name"] == "base_A"


class TestTriggerEndpoint:
    def test_unauthenticated_rejected(self, client: TestClient) -> None:
        res = client.post("/api/admin/dr/walg/base-backups")
        assert res.status_code in (401, 403)

    def test_non_admin_rejected(self, user_client: TestClient) -> None:
        res = user_client.post("/api/admin/dr/walg/base-backups")
        assert res.status_code == 403

    def test_success_path_records_run_and_audit(
        self,
        admin_client: TestClient,
        db_session: Session,
    ) -> None:
        baseline_runs = len(db_session.scalars(select(WalgBaseBackup)).all())
        baseline_audits = len(
            db_session.scalars(
                select(AuditLog).where(AuditLog.event_type == "walg.base_backup.complete")
            ).all()
        )

        with patch(
            "backend.core.ops.wal_g.subprocess.run",
            return_value=_proc(
                stdout=(
                    "Wrote backup with name base_done\nCOMPLETED: Total uploaded: 9999 bytes\n"
                ),
            ),
        ):
            res = admin_client.post("/api/admin/dr/walg/base-backups")

        assert res.status_code == 201, res.text
        body = res.json()
        assert body["success"] is True
        assert body["backup_name"] == "base_done"
        assert body["size_bytes"] == 9999

        db_session.expire_all()
        runs = db_session.scalars(select(WalgBaseBackup)).all()
        assert len(runs) == baseline_runs + 1
        new_run = next(r for r in runs if r.backup_name == "base_done")
        assert new_run.status == STATUS_SUCCESS
        assert new_run.source == SOURCE_MANUAL

        # Both start + complete audit events must land.
        audits_complete = db_session.scalars(
            select(AuditLog).where(AuditLog.event_type == "walg.base_backup.complete")
        ).all()
        assert len(audits_complete) == baseline_audits + 1
        evt = audits_complete[-1]
        assert evt.outcome == "success"
        assert evt.target_id == body["run_id"]

    def test_failure_path_persists_redacted_error(
        self,
        admin_client: TestClient,
        db_session: Session,
    ) -> None:
        leaky = "error: bad creds AKIAIOSFODNN7EXAMPLE blah"
        with patch(
            "backend.core.ops.wal_g.subprocess.run",
            return_value=_proc(returncode=1, stderr=leaky),
        ):
            res = admin_client.post("/api/admin/dr/walg/base-backups")

        body = res.json()
        # 201 is the success-path code. A wal-g exit-code failure
        # is still a 201 from the HTTP perspective — the run was
        # recorded; success/failure is in the body. This matches
        # the verify-backup endpoint's contract.
        assert res.status_code == 201
        assert body["success"] is False
        assert "AKIAIOSFODNN7EXAMPLE" not in (body.get("error") or "")

        # The DB row must also have the redacted error.
        db_session.expire_all()
        rows = db_session.scalars(
            select(WalgBaseBackup).order_by(
                WalgBaseBackup.started_at.desc()  # type: ignore[attr-defined]
            )
        ).all()
        latest = rows[0]
        assert "AKIAIOSFODNN7EXAMPLE" not in (latest.error_text or "")

    def test_concurrent_run_returns_409(
        self,
        admin_client: TestClient,
        db_session: Session,
    ) -> None:
        # Seed a stuck running row to simulate a previous crash.
        from datetime import datetime, timezone

        stuck = WalgBaseBackup(
            status=STATUS_RUNNING,
            started_at=datetime.now(timezone.utc),
            source=SOURCE_MANUAL,
        )
        db_session.add(stuck)
        db_session.commit()

        with patch(
            "backend.core.ops.wal_g.subprocess.run",
            return_value=_proc(stdout=""),
        ) as run_mock:
            res = admin_client.post("/api/admin/dr/walg/base-backups")

        assert res.status_code == 409
        # Subprocess must NOT have been invoked — guard ran first.
        assert run_mock.call_count == 0


class TestClearRunningEndpoint:
    def test_unauthenticated_rejected(self, client: TestClient) -> None:
        res = client.delete("/api/admin/dr/walg/base-backups/running")
        assert res.status_code in (401, 403)

    def test_non_admin_rejected(self, user_client: TestClient) -> None:
        res = user_client.delete("/api/admin/dr/walg/base-backups/running")
        assert res.status_code == 403

    def test_clears_stuck_rows_and_unblocks_trigger(
        self,
        admin_client: TestClient,
        db_session: Session,
    ) -> None:
        from datetime import datetime, timezone

        stuck = WalgBaseBackup(
            status=STATUS_RUNNING,
            started_at=datetime.now(timezone.utc),
            source=SOURCE_MANUAL,
        )
        db_session.add(stuck)
        db_session.commit()

        # Confirm the trigger is blocked by the stuck row first.
        with patch(
            "backend.core.ops.wal_g.subprocess.run",
            return_value=_proc(stdout=""),
        ):
            blocked = admin_client.post("/api/admin/dr/walg/base-backups")
        assert blocked.status_code == 409

        # Clear the stuck row.
        cleared = admin_client.delete("/api/admin/dr/walg/base-backups/running")
        assert cleared.status_code == 200, cleared.text
        assert cleared.json()["cleared"] >= 1

        # Trigger should now succeed.
        db_session.expire_all()
        with patch(
            "backend.core.ops.wal_g.subprocess.run",
            return_value=_proc(
                stdout="Wrote backup with name base_after_clear\n"
                "COMPLETED: Total uploaded: 1 bytes\n"
            ),
        ):
            unblocked = admin_client.post("/api/admin/dr/walg/base-backups")
        assert unblocked.status_code == 201, unblocked.text

        # Audit event must also land.
        audits = db_session.scalars(
            select(AuditLog).where(AuditLog.event_type == "walg.base_backup.cleared")
        ).all()
        assert len(audits) >= 1
        assert (audits[-1].details or {}).get("cleared_count") >= 1

    def test_clears_zero_when_no_stuck_rows(
        self, admin_client: TestClient, db_session: Session
    ) -> None:
        # No setup — table may have other rows but none in 'running'.
        # Confirm baseline first.
        running_count = len(
            db_session.scalars(
                select(WalgBaseBackup).where(WalgBaseBackup.status == STATUS_RUNNING)
            ).all()
        )
        if running_count > 0:
            # Defensive: clean up before asserting "no rows cleared".
            admin_client.delete("/api/admin/dr/walg/base-backups/running")

        res = admin_client.delete("/api/admin/dr/walg/base-backups/running")
        assert res.status_code == 200
        assert res.json()["cleared"] == 0
