"""Proven worker termination releases concurrency without fabricating usage."""

from __future__ import annotations

import os
import subprocess
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pytest
from sqlmodel import Session, select

from backend.models.audit.logs import AuditLog
from backend.models.usage.admissions import UsageAdmission
from backend.modules.metering.admission import committed_usage, reserve
from backend.modules.metering.reconcile import release_stopped_worker_slot
from backend.modules.metering.resources import active_batch_jobs

pytestmark = pytest.mark.integration


def _reservation(session: Session, tenant_id: uuid.UUID):
    return reserve(
        session,
        tenant_id=tenant_id,
        metric="compute_ms",
        quantity=1,
        limit=None,
        since=datetime(2020, 1, 1, tzinfo=timezone.utc),
        operation_id=uuid.uuid4(),
        details={"kind": "job", "actor": "process_connector_sync", "message_id": str(uuid.uuid4())},
    )


def test_stopped_worker_slot_keeps_uncertain_usage_and_records_evidence(db_session: Session):
    tenant_id = uuid.uuid4()
    row = _reservation(db_session, tenant_id)
    assert active_batch_jobs(db_session, tenant_id) == 1
    release_stopped_worker_slot(
        db_session,
        tenant_id=tenant_id,
        admission_id=row.id,
        operator="operator@example.com",
        evidence="Verified execution terminated using its provider execution record.",
    )
    db_session.commit()
    assert active_batch_jobs(db_session, tenant_id) == 0
    assert row.actual is None and row.status == "uncertain"
    assert committed_usage(
        db_session,
        tenant_id=tenant_id,
        metric="compute_ms",
        since=datetime(2020, 1, 1, tzinfo=timezone.utc),
    ) == (0, 1)
    audit = db_session.exec(
        select(AuditLog).where(
            AuditLog.target_id == str(row.id),
            AuditLog.event_type == "admin.usage.worker_slot_released",
        )
    ).one()
    assert audit.details["evidence"].startswith("Verified execution terminated")


def test_slot_release_rejects_missing_evidence_and_non_worker_reservations(db_session: Session):
    tenant_id = uuid.uuid4()
    row = _reservation(db_session, tenant_id)
    with pytest.raises(ValueError, match="evidence"):
        release_stopped_worker_slot(
            db_session, tenant_id=tenant_id, admission_id=row.id, operator="operator", evidence=""
        )
    row.details = {"kind": "job"}
    db_session.add(row)
    db_session.flush()
    with pytest.raises(ValueError, match="not an unsettled worker"):
        release_stopped_worker_slot(
            db_session,
            tenant_id=tenant_id,
            admission_id=row.id,
            operator="operator",
            evidence="Termination record",
        )
    assert active_batch_jobs(db_session, tenant_id) == 1


def test_slot_is_not_released_when_required_audit_fails(db_session: Session, monkeypatch):
    tenant_id = uuid.uuid4()
    row = _reservation(db_session, tenant_id)
    db_session.commit()

    def fail_audit(**_kwargs):
        raise RuntimeError("audit unavailable")

    monkeypatch.setattr("backend.modules.metering.reconcile.record_event", fail_audit)
    with pytest.raises(RuntimeError, match="audit unavailable"):
        release_stopped_worker_slot(
            db_session,
            tenant_id=tenant_id,
            admission_id=row.id,
            operator="operator",
            evidence="Worker termination record",
        )
    db_session.commit()
    db_session.refresh(row)
    assert row.actual is None and row.status == "reserved"
    assert active_batch_jobs(db_session, tenant_id) == 1


@pytest.mark.parametrize(
    "command",
    [["scripts/reconcile-resource-usage.py"], ["-m", "backend.modules.metering.reconcile_cli"]],
)
def test_operator_command_commits_slot_release(engine, tmp_path: Path, command: list[str]):
    tenant_id = uuid.uuid4()
    with Session(engine) as session:
        row = _reservation(session, tenant_id)
        row_id = row.id
        session.commit()
    evidence = tmp_path / "termination-evidence.txt"
    evidence.write_text("Execution record confirms the worker has stopped.")
    env = {
        **os.environ,
        "LODGE_DATABASE_URL": engine.url.render_as_string(hide_password=False),
    }
    try:
        result = subprocess.run(
            [
                sys.executable,
                *command,
                str(row_id),
                "--tenant",
                str(tenant_id),
                "--apply",
                "--release-stopped-worker-slot",
                "--operator",
                "operator@example.com",
                "--evidence-file",
                str(evidence),
            ],
            env=env,
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
        assert result.returncode == 0, result.stderr
        with Session(engine) as session:
            assert active_batch_jobs(session, tenant_id) == 0
            stored = session.get(UsageAdmission, row_id)
            assert stored is not None and stored.actual is None and stored.status == "uncertain"
    finally:
        with Session(engine) as session:
            stored = session.get(UsageAdmission, row_id)
            if stored is not None:
                session.delete(stored)
                session.commit()
