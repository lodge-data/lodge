"""VM worker slots follow the supervised process tree, not a heartbeat."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlmodel import Session, select

from backend.config import settings
from backend.core.ops.worker_owner_lock import create_owner_lock
from backend.models.audit.logs import AuditLog
from backend.modules.metering.admission import reserve
from backend.modules.metering.resources import active_batch_jobs
from backend.modules.metering.worker_slot_recovery import recover_one_vm_worker_slot


def _admission(session: Session, tenant: uuid.UUID, token: str):
    row = reserve(
        session,
        tenant_id=tenant,
        metric="compute_ms",
        quantity=1,
        limit=None,
        since=datetime(2020, 1, 1, tzinfo=timezone.utc),
        operation_id=uuid.uuid4(),
        details={
            "kind": "job",
            "actor": "process_connector_sync",
            "message_id": str(uuid.uuid4()),
            "execution_owner": {"provider": "docker_vm", "execution": token},
        },
    )
    session.commit()
    return row


def test_vm_slot_recovery_requires_the_actual_process_tree_lock(db_session, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "worker_recovery_lock_dir", str(tmp_path))
    tenant = uuid.uuid4()
    with create_owner_lock(str(tmp_path)) as (token, _fd):
        row = _admission(db_session, tenant, token)
        assert recover_one_vm_worker_slot(db_session) == 0
        assert active_batch_jobs(db_session, tenant) == 1
    assert recover_one_vm_worker_slot(db_session) == 1
    db_session.refresh(row)
    assert row.actual is None and row.status == "uncertain"
    assert active_batch_jobs(db_session, tenant) == 0
    audit = db_session.exec(
        select(AuditLog).where(
            AuditLog.target_id == str(row.id),
            AuditLog.event_type == "system.usage.worker_slot_released",
        )
    ).one()
    assert token in audit.details["evidence"]


def test_missing_vm_owner_lock_is_not_proof_of_stopping(db_session, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "worker_recovery_lock_dir", str(tmp_path))
    tenant = uuid.uuid4()
    row = _admission(db_session, tenant, str(uuid.uuid4()))
    assert recover_one_vm_worker_slot(db_session) == 0
    db_session.refresh(row)
    assert row.actual is None and active_batch_jobs(db_session, tenant) == 1


def test_one_stopped_worker_releases_all_its_slots_in_one_check(db_session, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "worker_recovery_lock_dir", str(tmp_path))
    tenant = uuid.uuid4()
    with create_owner_lock(str(tmp_path)) as (token, _fd):
        rows = [_admission(db_session, tenant, token) for _ in range(4)]
        assert recover_one_vm_worker_slot(db_session) == 0
    assert recover_one_vm_worker_slot(db_session) == 4
    assert active_batch_jobs(db_session, tenant) == 0
    for row in rows:
        db_session.refresh(row)
        assert row.actual is None and row.details["concurrency_released"] is True


def test_worker_recovery_bounds_each_tick_and_continues_the_next(db_session, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "worker_recovery_lock_dir", str(tmp_path))
    tenant = uuid.uuid4()
    with create_owner_lock(str(tmp_path)) as (token, _fd):
        for _ in range(33):
            _admission(db_session, tenant, token)
    assert recover_one_vm_worker_slot(db_session) == 32
    assert active_batch_jobs(db_session, tenant) == 1
    assert recover_one_vm_worker_slot(db_session) == 1
    assert active_batch_jobs(db_session, tenant) == 0


def test_owner_file_is_kept_until_process_and_usage_are_finished(db_session, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "worker_recovery_lock_dir", str(tmp_path))
    tenant = uuid.uuid4()
    with create_owner_lock(str(tmp_path)) as (token, _fd):
        row = _admission(db_session, tenant, token)
        assert recover_one_vm_worker_slot(db_session) == 0
        assert (tmp_path / token).exists()
    assert recover_one_vm_worker_slot(db_session) == 1
    assert (tmp_path / token).exists()
    row.actual = 9
    row.status = "completed"
    db_session.add(row)
    db_session.commit()
    assert recover_one_vm_worker_slot(db_session) == 0
    assert not (tmp_path / token).exists()
