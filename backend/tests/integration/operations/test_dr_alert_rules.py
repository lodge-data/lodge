"""Integration tests for the DR alert rules."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest
from sqlmodel import Session

from backend.config import Settings
from backend.models.communications.alert_channels import SEVERITY_CRITICAL, SEVERITY_WARNING
from backend.models.operations.object_storage_restore_drills import (
    SOURCE_MANUAL as OBJ_SOURCE_MANUAL,
)
from backend.models.operations.object_storage_restore_drills import (
    STATUS_FAILURE as OBJ_STATUS_FAILURE,
)
from backend.models.operations.object_storage_restore_drills import (
    ObjectStorageRestoreDrill,
)
from backend.models.operations.pitr_restore_drills import (
    SOURCE_MANUAL as PITR_SOURCE_MANUAL,
)
from backend.models.operations.pitr_restore_drills import (
    STATUS_FAILURE as PITR_STATUS_FAILURE,
)
from backend.models.operations.pitr_restore_drills import (
    STATUS_SUCCESS as PITR_STATUS_SUCCESS,
)
from backend.models.operations.pitr_restore_drills import (
    PitrRestoreDrill,
)
from backend.models.operations.walg_base_backups import (
    SOURCE_MANUAL as WALG_SOURCE_MANUAL,
)
from backend.models.operations.walg_base_backups import (
    STATUS_SUCCESS as WALG_STATUS_SUCCESS,
)
from backend.models.operations.walg_base_backups import (
    WalgBaseBackup,
)
from backend.modules.dr_alerts.rules import (
    check_archiver_failure,
    check_drill_failure,
    check_replication,
    check_stale_backup,
)

pytestmark = pytest.mark.integration


def _settings(threshold_hours: int = 36, archiver_window: int = 1) -> Settings:
    return Settings(
        secret_key="x" * 32,
        dr_stale_backup_threshold_hours=threshold_hours,
        dr_archiver_failure_window_hours=archiver_window,
        object_storage_backend="local",
    )


# ---------------------------------------------------------------------------
# stale_backup
# ---------------------------------------------------------------------------


class TestStaleBackup:
    def test_no_backups_ever_critical(self, db_session: Session) -> None:
        # Make sure no walg rows exist for this test.
        db_session.execute(__import__("sqlalchemy").text("DELETE FROM walg_base_backups"))
        db_session.commit()

        verdict = check_stale_backup(db_session, settings=_settings())
        assert verdict is not None
        assert verdict.severity == SEVERITY_CRITICAL
        assert verdict.fingerprint == "dr.stale_backup:never"

    def test_recent_success_silent(self, db_session: Session) -> None:
        # A backup completed an hour ago — well under the 36h
        # threshold. Rule must return None.
        row = WalgBaseBackup(
            status=WALG_STATUS_SUCCESS,
            started_at=datetime.now(timezone.utc) - timedelta(hours=1),
            finished_at=datetime.now(timezone.utc),
            source=WALG_SOURCE_MANUAL,
        )
        db_session.add(row)
        db_session.commit()

        verdict = check_stale_backup(db_session, settings=_settings())
        assert verdict is None

    def test_overdue_backup_critical(self, db_session: Session) -> None:
        # Last success was 48h ago > 36h threshold.
        row = WalgBaseBackup(
            status=WALG_STATUS_SUCCESS,
            started_at=datetime.now(timezone.utc) - timedelta(hours=48),
            finished_at=datetime.now(timezone.utc) - timedelta(hours=48),
            source=WALG_SOURCE_MANUAL,
        )
        db_session.add(row)
        db_session.commit()

        verdict = check_stale_backup(db_session, settings=_settings())
        assert verdict is not None
        assert verdict.severity == SEVERITY_CRITICAL
        assert "stale" in verdict.title.lower()
        assert verdict.fingerprint == "dr.stale_backup:overdue"

    def test_fingerprint_stable_across_calls(self, db_session: Session) -> None:
        # Two ticks with the same overdue state must produce the
        # same fingerprint so dispatch_alert dedups.
        row = WalgBaseBackup(
            status=WALG_STATUS_SUCCESS,
            started_at=datetime.now(timezone.utc) - timedelta(hours=72),
            finished_at=datetime.now(timezone.utc) - timedelta(hours=72),
            source=WALG_SOURCE_MANUAL,
        )
        db_session.add(row)
        db_session.commit()

        v1 = check_stale_backup(db_session, settings=_settings())
        v2 = check_stale_backup(db_session, settings=_settings())
        assert v1 is not None and v2 is not None
        assert v1.fingerprint == v2.fingerprint


# ---------------------------------------------------------------------------
# archiver_failure
# ---------------------------------------------------------------------------


class TestArchiverFailure:
    def test_no_failures_silent(self, db_session: Session) -> None:
        # The test cluster's archiver hasn't had any failures
        # recorded; pg_stat_archiver row is present but
        # last_failed_time is NULL.
        verdict = check_archiver_failure(db_session, settings=_settings())
        assert verdict is None

    def test_recent_failure_alerts(self, db_session: Session) -> None:
        # Patch the SQL execute to return a stub row with a
        # recent failed time and no later success.
        recent = datetime.now(timezone.utc) - timedelta(minutes=10)

        class _StubRow:
            def __getitem__(self, idx):
                return [recent, None, 5][idx]

        class _StubResult:
            def first(self):
                return _StubRow()

        with patch.object(db_session, "execute", return_value=_StubResult()):
            verdict = check_archiver_failure(db_session, settings=_settings(archiver_window=1))
        assert verdict is not None
        assert verdict.severity == SEVERITY_CRITICAL
        # Per-occurrence fingerprint includes the failure
        # timestamp, so a fresh failure pages even if a recent
        # one already suppressed.
        assert str(int(recent.timestamp())) in verdict.fingerprint

    def test_recovered_after_failure_silent(self, db_session: Session) -> None:
        # Failure happened, but a successful archive happened
        # AFTER it. Rule must consider archiver healthy.
        long_ago = datetime.now(timezone.utc) - timedelta(hours=10)
        recent = datetime.now(timezone.utc) - timedelta(minutes=5)

        class _StubRow:
            def __getitem__(self, idx):
                return [long_ago, recent, 1][idx]

        class _StubResult:
            def first(self):
                return _StubRow()

        with patch.object(db_session, "execute", return_value=_StubResult()):
            verdict = check_archiver_failure(db_session, settings=_settings())
        assert verdict is None

    def test_old_failure_outside_window_silent(self, db_session: Session) -> None:
        # 24h-old failure is outside the 1h window — not
        # actionable now, the operator already saw it (or didn't,
        # but spamming again is wrong).
        old = datetime.now(timezone.utc) - timedelta(hours=24)

        class _StubRow:
            def __getitem__(self, idx):
                return [old, None, 1][idx]

        class _StubResult:
            def first(self):
                return _StubRow()

        with patch.object(db_session, "execute", return_value=_StubResult()):
            verdict = check_archiver_failure(db_session, settings=_settings(archiver_window=1))
        assert verdict is None


# ---------------------------------------------------------------------------
# replication
# ---------------------------------------------------------------------------


class TestReplication:
    def test_local_backend_silent(self, db_session: Session) -> None:
        # Local-FS backend reports every gate as not_applicable;
        # rule must NOT alert.
        verdict = check_replication(db_session, settings=_settings())
        assert verdict is None

    def test_failed_gate_alerts(self, db_session: Session) -> None:
        # Mock the readiness probe to return a failed gate.
        import backend.modules.object_storage.readiness as readiness_mod

        fake_report = readiness_mod.ObjectStorageReadiness(
            backend_type="s3",
            bucket="b",
            checked_at=datetime.now(timezone.utc),
            ready=False,
            gates=[
                readiness_mod.ObjectStorageGate(
                    name="replication",
                    status=readiness_mod.STATUS_FAILED,
                    value="1 disabled rule(s)",
                    message="rules exist but every one is Disabled",
                ),
            ],
        )
        with patch(
            "backend.modules.object_storage.readiness.evaluate_object_storage_readiness",
            return_value=fake_report,
        ):
            verdict = check_replication(db_session)
        assert verdict is not None
        assert verdict.severity == SEVERITY_WARNING
        assert "replication" in verdict.fingerprint


# ---------------------------------------------------------------------------
# drill_failure
# ---------------------------------------------------------------------------


class TestDrillFailure:
    def test_no_drills_silent(self, db_session: Session) -> None:
        # Clean slate: no drill rows. Rule must return None.
        for table in ("pitr_restore_drills", "object_storage_restore_drills"):
            db_session.execute(__import__("sqlalchemy").text(f"DELETE FROM {table}"))
        db_session.commit()

        verdict = check_drill_failure(db_session)
        assert verdict is None

    def test_failed_pitr_drill_alerts(self, db_session: Session) -> None:
        for table in ("pitr_restore_drills", "object_storage_restore_drills"):
            db_session.execute(__import__("sqlalchemy").text(f"DELETE FROM {table}"))
        db_session.commit()

        drill = PitrRestoreDrill(
            status=PITR_STATUS_FAILURE,
            started_at=datetime.now(timezone.utc),
            finished_at=datetime.now(timezone.utc),
            error_text="alembic_version_table empty",
            source=PITR_SOURCE_MANUAL,
        )
        db_session.add(drill)
        db_session.commit()
        db_session.refresh(drill)

        verdict = check_drill_failure(db_session)
        assert verdict is not None
        assert verdict.severity == SEVERITY_WARNING
        assert "pitr" in verdict.fingerprint
        assert str(drill.id) in verdict.fingerprint

    def test_recent_success_after_failure_silent(self, db_session: Session) -> None:
        # If the latest drill is success, the rule must NOT
        # alert even when an older drill failed.
        for table in ("pitr_restore_drills", "object_storage_restore_drills"):
            db_session.execute(__import__("sqlalchemy").text(f"DELETE FROM {table}"))
        db_session.commit()

        old_failure = PitrRestoreDrill(
            status=PITR_STATUS_FAILURE,
            started_at=datetime.now(timezone.utc) - timedelta(hours=2),
            finished_at=datetime.now(timezone.utc) - timedelta(hours=2),
            source=PITR_SOURCE_MANUAL,
        )
        recent_success = PitrRestoreDrill(
            status=PITR_STATUS_SUCCESS,
            started_at=datetime.now(timezone.utc),
            finished_at=datetime.now(timezone.utc),
            source=PITR_SOURCE_MANUAL,
        )
        db_session.add(old_failure)
        db_session.add(recent_success)
        db_session.commit()

        verdict = check_drill_failure(db_session)
        assert verdict is None

    def test_picks_most_recent_failed_drill_across_types(self, db_session: Session) -> None:
        # Two failed drills (one PITR, one object-storage); rule
        # picks whichever is newer.
        for table in ("pitr_restore_drills", "object_storage_restore_drills"):
            db_session.execute(__import__("sqlalchemy").text(f"DELETE FROM {table}"))
        db_session.commit()

        older_pitr = PitrRestoreDrill(
            status=PITR_STATUS_FAILURE,
            started_at=datetime.now(timezone.utc) - timedelta(hours=2),
            finished_at=datetime.now(timezone.utc) - timedelta(hours=2),
            source=PITR_SOURCE_MANUAL,
        )
        newer_obj = ObjectStorageRestoreDrill(
            status=OBJ_STATUS_FAILURE,
            started_at=datetime.now(timezone.utc),
            finished_at=datetime.now(timezone.utc),
            source=OBJ_SOURCE_MANUAL,
            sample_size=10,
            success_count=8,
            failure_count=2,
        )
        db_session.add(older_pitr)
        db_session.add(newer_obj)
        db_session.commit()
        db_session.refresh(newer_obj)

        verdict = check_drill_failure(db_session)
        assert verdict is not None
        assert "object_storage" in verdict.fingerprint
        assert str(newer_obj.id) in verdict.fingerprint
