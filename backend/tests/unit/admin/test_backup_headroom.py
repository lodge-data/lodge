"""Unit tests for making room before a scheduled dump.

A full backup volume used to wedge the whole system: ``pg_dump`` writes
into the directory the old dumps occupy, so it failed with "No space left
on device", and the retention purge that would have freed the space only
runs after a dump succeeds.
"""

from __future__ import annotations

import os
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

import pytest

import backend.core.ops.backup as backup_ops
from backend.core.ops.backup.store import LocalBackupStore


def _dump(
    directory: Path, name: str, *, size: int, age_offset: float, complete: bool = True
) -> Path:
    """Write a dummy dump of a given size with a controlled mtime.

    ``complete=False`` models a leftover with no completion marker.
    """
    path = directory / name
    path.write_bytes(b"\0" * size)
    if complete:
        LocalBackupStore(str(directory)).mark_complete(name, size)
    mtime = time.time() - age_offset
    os.utime(path, (mtime, mtime))
    return path


def _local(directory: Path):
    return (
        patch.object(backup_ops.settings, "backup_store", "local"),
        patch.object(backup_ops.settings, "backup_dir", str(directory)),
    )


class TestEstimateNextBackupBytes:
    def test_zero_when_no_history(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            store, directory = _local(Path(tmpdir))
            with store, directory:
                assert backup_ops.estimate_next_backup_bytes() == 0

    def test_uses_largest_recent_dump_with_headroom(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            d = Path(tmpdir)
            _dump(d, "lodge-20260101-030000.dump", size=100, age_offset=0)
            _dump(d, "lodge-20260101-020000.dump", size=200, age_offset=1)
            _dump(d, "lodge-20260101-010000.dump", size=50, age_offset=2)
            store, directory = _local(d)
            with store, directory:
                assert backup_ops.estimate_next_backup_bytes() == int(200 * 1.25)

    def test_an_old_outlier_does_not_set_the_estimate(self) -> None:
        """Only the newest few dumps are sampled, so one huge old file fades."""
        with tempfile.TemporaryDirectory() as tmpdir:
            d = Path(tmpdir)
            _dump(d, "lodge-20260101-040000.dump", size=100, age_offset=0)
            _dump(d, "lodge-20260101-030000.dump", size=100, age_offset=1)
            _dump(d, "lodge-20260101-020000.dump", size=100, age_offset=2)
            _dump(d, "lodge-20260101-010000.dump", size=9_000, age_offset=3)
            store, directory = _local(d)
            with store, directory:
                assert backup_ops.estimate_next_backup_bytes() == int(100 * 1.25)


class TestReclaimSpaceForBackup:
    def test_deletes_nothing_when_there_is_room(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            d = Path(tmpdir)
            _dump(d, "lodge-20260101-030000.dump", size=100, age_offset=0)
            _dump(d, "lodge-20260101-020000.dump", size=100, age_offset=1)
            _dump(d, "lodge-20260101-010000.dump", size=100, age_offset=2)
            store, directory = _local(d)
            with store, directory, patch.object(backup_ops, "free_space_bytes", return_value=10**9):
                assert backup_ops.reclaim_space_for_backup() == []
            assert len(list(d.glob("*.dump"))) == 3

    def test_deletes_oldest_first_until_the_estimate_fits(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            d = Path(tmpdir)
            _dump(d, "lodge-20260101-040000.dump", size=100, age_offset=0)
            _dump(d, "lodge-20260101-030000.dump", size=100, age_offset=1)
            _dump(d, "lodge-20260101-020000.dump", size=100, age_offset=2)
            _dump(d, "lodge-20260101-010000.dump", size=100, age_offset=3)
            # Needs int(100 * 1.25) == 125 and only 30 is free, so freeing one
            # 100-byte file is enough.
            store, directory = _local(d)
            with store, directory, patch.object(backup_ops, "free_space_bytes", return_value=30):
                deleted = backup_ops.reclaim_space_for_backup()
        assert deleted == ["lodge-20260101-010000.dump"]

    def test_never_purges_below_the_floor(self) -> None:
        """Even with no room at all, two dumps survive: one is not a history."""
        with tempfile.TemporaryDirectory() as tmpdir:
            d = Path(tmpdir)
            _dump(d, "lodge-20260101-030000.dump", size=100, age_offset=0)
            _dump(d, "lodge-20260101-020000.dump", size=100, age_offset=1)
            _dump(d, "lodge-20260101-010000.dump", size=100, age_offset=2)
            store, directory = _local(d)
            with store, directory, patch.object(backup_ops, "free_space_bytes", return_value=0):
                deleted = backup_ops.reclaim_space_for_backup()
            remaining = sorted(p.name for p in d.glob("*.dump"))
        assert deleted == ["lodge-20260101-010000.dump"]
        assert remaining == [
            "lodge-20260101-020000.dump",
            "lodge-20260101-030000.dump",
        ]

    def test_remote_store_reclaims_nothing(self) -> None:
        """There is no local disk to run out of, so the question does not apply."""
        with tempfile.TemporaryDirectory() as tmpdir:
            store, directory = _local(Path(tmpdir))
            with store, directory, patch.object(backup_ops, "free_space_bytes", return_value=None):
                assert backup_ops.reclaim_space_for_backup() == []

    def test_rejects_a_floor_below_one(self) -> None:
        with pytest.raises(ValueError):
            backup_ops.reclaim_space_for_backup(min_retained=0)


class TestFreeSpaceBytes:
    def test_reports_a_positive_size_for_a_local_store(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            store, directory = _local(Path(tmpdir))
            with store, directory:
                free = backup_ops.free_space_bytes()
        assert free is not None and free > 0


class TestGlobalRetentionLookup:
    """The cluster-wide dump must read the cluster-wide retention row."""

    def test_ignores_a_tenant_override(self) -> None:
        import uuid as _uuid

        from backend.core.ops.tasks.compliance import backup as scheduled_backup
        from backend.models.operations.backup_schedules import BackupScheduleConfig

        captured: dict[str, object] = {}

        class _Scalars:
            def one_or_none(self):
                return BackupScheduleConfig(id=_uuid.uuid4(), tenant_id=None, retention_count=3)

        class _Session:
            def scalars(self, statement):
                captured["statement"] = str(statement)
                return _Scalars()

        assert scheduled_backup._get_retention_count(_Session()) == 3
        # The query must constrain the scope rather than taking any row.
        assert "tenant_id IS NULL" in captured["statement"]
