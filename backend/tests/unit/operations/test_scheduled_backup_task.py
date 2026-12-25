from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

import backend.core.ops.tasks.compliance.backup as scheduled_backup

pytestmark = pytest.mark.unit


def test_scheduled_backup_releases_database_connection_before_pg_dump(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[str] = []
    session = MagicMock()
    session.commit.side_effect = lambda: events.append("commit")
    monkeypatch.setattr(scheduled_backup, "_get_retention_count", lambda _session: 7)

    def create_backup() -> object:
        events.append("pg_dump")
        return SimpleNamespace(filename="lodge.dump", size_bytes=42)

    monkeypatch.setattr(scheduled_backup.backup_ops, "create_backup", create_backup)
    monkeypatch.setattr(scheduled_backup.backup_ops, "apply_retention", lambda count: [])
    monkeypatch.setattr(scheduled_backup, "record_event", MagicMock())

    scheduled_backup.run_scheduled_backup(session)

    assert events == ["commit", "pg_dump"]
