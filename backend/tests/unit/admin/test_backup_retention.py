"""Unit tests for ``backup_ops.apply_retention``."""

from __future__ import annotations

import tempfile
import time
from pathlib import Path
from unittest.mock import patch

import pytest

import backend.core.ops.backup as backup_ops
from backend.core.ops.backup.store import LocalBackupStore


def _touch(directory: Path, name: str, age_offset: float = 0.0) -> Path:
    """Create a dummy .dump file with a specific mtime offset in seconds."""
    p = directory / name
    p.write_bytes(b"dummy")
    # Retention only counts dumps carrying a completion marker.
    LocalBackupStore(str(directory)).mark_complete(name, p.stat().st_size)
    mtime = time.time() - age_offset
    import os

    os.utime(p, (mtime, mtime))
    return p


class TestApplyRetention:
    def test_deletes_oldest_files_beyond_count(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            d = Path(tmpdir)
            # Create 5 files, newest to oldest.
            _touch(d, "lodge-20260101-050000.dump", age_offset=0)
            _touch(d, "lodge-20260101-040000.dump", age_offset=1)
            _touch(d, "lodge-20260101-030000.dump", age_offset=2)
            _touch(d, "lodge-20260101-020000.dump", age_offset=3)
            _touch(d, "lodge-20260101-010000.dump", age_offset=4)
            with (
                patch.object(backup_ops.settings, "backup_store", "local"),
                patch.object(backup_ops.settings, "backup_dir", str(d)),
            ):
                deleted = backup_ops.apply_retention(3)
        assert len(deleted) == 2
        assert "lodge-20260101-010000.dump" in deleted
        assert "lodge-20260101-020000.dump" in deleted

    def test_no_deletion_when_count_not_exceeded(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            d = Path(tmpdir)
            _touch(d, "lodge-20260101-050000.dump", age_offset=0)
            _touch(d, "lodge-20260101-040000.dump", age_offset=1)
            with (
                patch.object(backup_ops.settings, "backup_store", "local"),
                patch.object(backup_ops.settings, "backup_dir", str(d)),
            ):
                deleted = backup_ops.apply_retention(5)
        assert deleted == []

    def test_retention_count_one_keeps_only_newest(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            d = Path(tmpdir)
            _touch(d, "lodge-20260101-050000.dump", age_offset=0)
            _touch(d, "lodge-20260101-040000.dump", age_offset=1)
            _touch(d, "lodge-20260101-030000.dump", age_offset=2)
            with (
                patch.object(backup_ops.settings, "backup_store", "local"),
                patch.object(backup_ops.settings, "backup_dir", str(d)),
            ):
                deleted = backup_ops.apply_retention(1)
        assert len(deleted) == 2
        assert "lodge-20260101-050000.dump" not in deleted

    def test_rejects_zero_retention_count(self) -> None:
        with pytest.raises(ValueError, match="retention_count"):
            backup_ops.apply_retention(0)

    def test_empty_directory_returns_no_deletions(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            with (
                patch.object(backup_ops.settings, "backup_store", "local"),
                patch.object(backup_ops.settings, "backup_dir", str(Path(tmpdir))),
            ):
                deleted = backup_ops.apply_retention(7)
        assert deleted == []

    def test_best_effort_skips_failed_delete(self) -> None:
        """A delete failure on one file must not prevent others from being deleted."""
        with tempfile.TemporaryDirectory() as tmpdir:
            d = Path(tmpdir)
            _touch(d, "lodge-20260101-050000.dump", age_offset=0)
            _touch(d, "lodge-20260101-040000.dump", age_offset=1)
            _touch(d, "lodge-20260101-030000.dump", age_offset=2)

            original_delete = backup_ops.delete_backup

            def _flaky_delete(filename: str) -> None:
                if filename == "lodge-20260101-030000.dump":
                    raise OSError("locked")
                original_delete(filename)

            with (
                patch.object(backup_ops.settings, "backup_store", "local"),
                patch.object(backup_ops.settings, "backup_dir", str(d)),
                patch.object(backup_ops, "delete_backup", side_effect=_flaky_delete),
            ):
                deleted = backup_ops.apply_retention(1)
        # Second-oldest was deleted; the locked oldest was skipped.
        assert "lodge-20260101-040000.dump" in deleted
        assert "lodge-20260101-030000.dump" not in deleted
