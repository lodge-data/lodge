"""Integration test for the DR alerts dispatcher tick."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest
from sqlmodel import Session

from backend.core.ops.tasks.compliance.dr_alerts import run_dr_alerts
from backend.models.operations.walg_base_backups import (
    SOURCE_MANUAL as WALG_SOURCE_MANUAL,
)
from backend.models.operations.walg_base_backups import (
    STATUS_SUCCESS as WALG_STATUS_SUCCESS,
)
from backend.models.operations.walg_base_backups import (
    WalgBaseBackup,
)

pytestmark = pytest.mark.integration


class TestRunDrAlerts:
    def test_no_failures_dispatches_nothing(self, db_session: Session) -> None:
        # Recent successful backup → stale_backup silent.
        # Test cluster has no archiver failures, no failed drills,
        # and a local-FS object-storage backend (replication
        # not_applicable). Dispatcher should call dispatch_alert
        # zero times.
        recent = WalgBaseBackup(
            status=WALG_STATUS_SUCCESS,
            started_at=datetime.now(timezone.utc),
            finished_at=datetime.now(timezone.utc),
            source=WALG_SOURCE_MANUAL,
        )
        db_session.add(recent)
        db_session.commit()

        with patch("backend.core.ops.tasks.compliance.dr_alerts.dispatch_alert") as mock_dispatch:
            run_dr_alerts(db_session)
        assert mock_dispatch.call_count == 0

    def test_stale_backup_dispatches(self, db_session: Session) -> None:
        # 72h-old success → stale_backup fires.
        # The other rules stay silent on the test cluster.
        old = WalgBaseBackup(
            status=WALG_STATUS_SUCCESS,
            started_at=datetime.now(timezone.utc) - timedelta(hours=72),
            finished_at=datetime.now(timezone.utc) - timedelta(hours=72),
            source=WALG_SOURCE_MANUAL,
        )
        db_session.add(old)
        db_session.commit()

        with patch("backend.core.ops.tasks.compliance.dr_alerts.dispatch_alert") as mock_dispatch:
            run_dr_alerts(db_session)
        assert mock_dispatch.call_count == 1
        # The single dispatched alert must be for stale_backup.
        kwargs = mock_dispatch.call_args.kwargs
        assert kwargs["fingerprint"] == "dr.stale_backup:overdue"

    def test_one_bad_rule_does_not_wedge_others(
        self, db_session: Session, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # One rule raises; the dispatcher must still call the
        # remaining rules (and dispatch their verdicts).
        old = WalgBaseBackup(
            status=WALG_STATUS_SUCCESS,
            started_at=datetime.now(timezone.utc) - timedelta(hours=72),
            finished_at=datetime.now(timezone.utc) - timedelta(hours=72),
            source=WALG_SOURCE_MANUAL,
        )
        db_session.add(old)
        db_session.commit()

        def _explode(*args, **kwargs):
            raise RuntimeError("synthetic rule failure")

        _explode.__name__ = "check_stale_backup"  # type: ignore[attr-defined]

        import backend.core.ops.tasks.compliance.dr_alerts as dr_alerts_task

        # Replace the FIRST rule (stale_backup) with an exploder.
        # The dispatcher should log + skip and proceed; since the
        # other rules don't fire on the test cluster, no alerts
        # dispatch but the function must not raise.
        monkeypatch.setattr(
            dr_alerts_task,
            "_RULES",
            (_explode,) + dr_alerts_task._RULES[1:],
        )

        with patch("backend.core.ops.tasks.compliance.dr_alerts.dispatch_alert") as mock_dispatch:
            # Must not raise.
            run_dr_alerts(db_session)
        assert mock_dispatch.call_count == 0
