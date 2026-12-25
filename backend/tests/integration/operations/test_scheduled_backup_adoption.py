"""Adoption of pre-marker dumps from real audit rows."""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest
from sqlmodel import Session

import backend.core.ops.backup as backup_ops
import backend.core.ops.tasks.compliance.backup as scheduled_backup
from backend.core.ops.audit_log import record_event

pytestmark = pytest.mark.integration


def test_only_dumps_with_a_matching_success_event_are_adopted(
    db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(backup_ops.settings, "backup_store", "local")
    monkeypatch.setattr(backup_ops.settings, "backup_dir", str(tmp_path))
    old = time.time() - 86_400
    sizes = {
        "lodge-20260101-030000.dump": 100,  # scheduled success, size matches
        "lodge-20260102-030000.dump": 100,  # scheduled success, but truncated since
        "lodge-20260103-030000.dump": 100,  # only a failure event
        "lodge-20260104-030000.dump": 100,  # manual success, size matches
    }
    for name, size in sizes.items():
        path = tmp_path / name
        path.write_bytes(b"\0" * size)
        os.utime(path, (old, old))
    (tmp_path / "lodge-20260102-030000.dump").write_bytes(b"\0" * 40)

    def event(event_type: str, name: str, outcome: str = "success") -> None:
        record_event(
            session=db_session,
            event_type=event_type,
            outcome=outcome,
            actor_email="scheduler",
            target_type="backup",
            target_id=name,
            details={"size_bytes": 100},
        )

    event("backup.scheduled", "lodge-20260101-030000.dump")
    event("backup.scheduled", "lodge-20260102-030000.dump")
    event("backup.scheduled", "lodge-20260103-030000.dump", outcome="failure")
    event("backup.create", "lodge-20260104-030000.dump")
    db_session.commit()

    adopted = scheduled_backup._adopt_recorded_backups(db_session)

    assert sorted(adopted) == ["lodge-20260101-030000.dump", "lodge-20260104-030000.dump"]
    assert sorted(e.filename for e in backup_ops.list_complete_backups()) == sorted(adopted)
