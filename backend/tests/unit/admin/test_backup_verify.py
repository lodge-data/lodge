"""Unit tests for ``backup_ops.verify_backup`` and ``verify_recent_backups``."""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

import backend.core.ops.backup as backup_ops


def _make_dump(directory: Path, name: str) -> Path:
    p = directory / name
    p.write_bytes(b"PGDMP\x00\x00")  # fake content — subprocess is mocked
    return p


class TestVerifyBackup:
    def test_valid_dump_returns_true_with_count(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            d = Path(tmpdir)
            _make_dump(d, "lodge-20260101-030000.dump")
            stdout = (
                "; Archive created at 2026-01-01\n"
                "1; 1 0 DATABASE - lodge postgres\n"
                "2; 2615 12345 SCHEMA - public postgres\n"
                "3; 1259 54321 TABLE public users postgres\n"
            )
            with (
                patch.object(backup_ops.settings, "backup_store", "local"),
                patch.object(backup_ops.settings, "backup_dir", str(d)),
                patch(
                    "subprocess.run",
                    return_value=MagicMock(returncode=0, stdout=stdout, stderr=""),
                ),
            ):
                result = backup_ops.verify_backup("lodge-20260101-030000.dump")

        assert result.valid is True
        assert result.object_count == 3
        assert result.error is None
        assert result.filename == "lodge-20260101-030000.dump"

    def test_uses_configured_pg_restore_binary(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            d = Path(tmpdir)
            _make_dump(d, "lodge-20260101-030000.dump")
            run = MagicMock(return_value=MagicMock(returncode=0, stdout="1; obj", stderr=""))
            with (
                patch.object(backup_ops.settings, "backup_store", "local"),
                patch.object(backup_ops.settings, "backup_dir", str(d)),
                patch.object(
                    backup_ops.settings,
                    "backup_pg_restore_bin",
                    "/opt/postgres/17/bin/pg_restore",
                ),
                patch("subprocess.run", run),
            ):
                backup_ops.verify_backup("lodge-20260101-030000.dump")

        assert run.call_args.args[0][0] == "/opt/postgres/17/bin/pg_restore"

    def test_corrupt_dump_returns_false_with_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            d = Path(tmpdir)
            _make_dump(d, "lodge-20260101-030000.dump")
            with (
                patch.object(backup_ops.settings, "backup_store", "local"),
                patch.object(backup_ops.settings, "backup_dir", str(d)),
                patch(
                    "subprocess.run",
                    return_value=MagicMock(
                        returncode=1,
                        stdout="",
                        stderr="pg_restore: error: invalid magic number",
                    ),
                ),
            ):
                result = backup_ops.verify_backup("lodge-20260101-030000.dump")

        assert result.valid is False
        assert result.object_count is None
        assert "magic number" in (result.error or "")

    def test_missing_pg_restore_binary_returns_false(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            d = Path(tmpdir)
            _make_dump(d, "lodge-20260101-030000.dump")
            with (
                patch.object(backup_ops.settings, "backup_store", "local"),
                patch.object(backup_ops.settings, "backup_dir", str(d)),
                patch("subprocess.run", side_effect=FileNotFoundError("pg_restore")),
            ):
                result = backup_ops.verify_backup("lodge-20260101-030000.dump")

        assert result.valid is False
        assert "pg_restore binary not found" in (result.error or "")

    def test_timeout_returns_false(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            d = Path(tmpdir)
            _make_dump(d, "lodge-20260101-030000.dump")
            with (
                patch.object(backup_ops.settings, "backup_store", "local"),
                patch.object(backup_ops.settings, "backup_dir", str(d)),
                patch(
                    "subprocess.run",
                    side_effect=subprocess.TimeoutExpired(cmd="pg_restore", timeout=30),
                ),
            ):
                result = backup_ops.verify_backup("lodge-20260101-030000.dump")

        assert result.valid is False
        assert "timed out" in (result.error or "")

    def test_zero_object_count_returns_false(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            d = Path(tmpdir)
            _make_dump(d, "lodge-20260101-030000.dump")
            # Only comment lines — no real objects
            stdout = "; Archive created at 2026-01-01\n; dbname: lodge\n"
            with (
                patch.object(backup_ops.settings, "backup_store", "local"),
                patch.object(backup_ops.settings, "backup_dir", str(d)),
                patch(
                    "subprocess.run",
                    return_value=MagicMock(returncode=0, stdout=stdout, stderr=""),
                ),
            ):
                result = backup_ops.verify_backup("lodge-20260101-030000.dump")

        assert result.valid is False
        assert result.object_count == 0
        assert "zero objects" in (result.error or "")

    def test_unknown_filename_raises_file_not_found(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            with (
                patch.object(backup_ops.settings, "backup_store", "local"),
                patch.object(backup_ops.settings, "backup_dir", str(Path(tmpdir))),
            ):
                with pytest.raises(FileNotFoundError):
                    backup_ops.verify_backup("lodge-missing.dump")

    def test_path_traversal_filename_raises_value_error(self) -> None:
        with pytest.raises(ValueError):
            backup_ops.verify_backup("../../etc/passwd.dump")

    def test_non_dump_extension_raises_value_error(self) -> None:
        with pytest.raises(ValueError):
            backup_ops.verify_backup("lodge-20260101.tar")


class TestVerifyRecentBackups:
    def test_verifies_n_most_recent(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            d = Path(tmpdir)
            for i in range(5):
                _make_dump(d, f"lodge-2026010{i}-030000.dump")

            stdout = "; header\n1; TABLE public users postgres\n"
            with (
                patch.object(backup_ops.settings, "backup_store", "local"),
                patch.object(backup_ops.settings, "backup_dir", str(d)),
                patch(
                    "subprocess.run",
                    return_value=MagicMock(returncode=0, stdout=stdout, stderr=""),
                ),
            ):
                results = backup_ops.verify_recent_backups(3)

        assert len(results) == 3

    def test_empty_directory_returns_empty_list(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            with (
                patch.object(backup_ops.settings, "backup_store", "local"),
                patch.object(backup_ops.settings, "backup_dir", str(Path(tmpdir))),
            ):
                results = backup_ops.verify_recent_backups(5)
        assert results == []

    def test_rejects_zero_count(self) -> None:
        with pytest.raises(ValueError, match="count"):
            backup_ops.verify_recent_backups(0)

    def test_file_deleted_between_list_and_verify_returns_failed_result(self) -> None:
        """Concurrent retention purge must not abort remaining verifications."""
        with tempfile.TemporaryDirectory() as tmpdir:
            d = Path(tmpdir)
            _make_dump(d, "lodge-20260101-050000.dump")
            _make_dump(d, "lodge-20260101-040000.dump")

            call_count = 0

            def _sometimes_missing(filename: str) -> backup_ops.BackupVerifyResult:
                nonlocal call_count
                call_count += 1
                if call_count == 1:
                    raise FileNotFoundError("deleted by concurrent purge")
                return backup_ops.BackupVerifyResult(
                    filename=filename,
                    valid=True,
                    object_count=5,
                    error=None,
                    verified_at=backup_ops.datetime.now(backup_ops.timezone.utc),
                )

            with (
                patch.object(backup_ops.settings, "backup_store", "local"),
                patch.object(backup_ops.settings, "backup_dir", str(d)),
                patch.object(backup_ops, "verify_backup", side_effect=_sometimes_missing),
            ):
                results = backup_ops.verify_recent_backups(2)

        assert len(results) == 2
        assert results[0].valid is False
        assert "removed during verification" in (results[0].error or "")
        assert results[1].valid is True

    def test_isolates_individual_failures(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            d = Path(tmpdir)
            _make_dump(d, "lodge-20260101-050000.dump")
            _make_dump(d, "lodge-20260101-040000.dump")
            _make_dump(d, "lodge-20260101-030000.dump")

            call_count = 0

            def _flaky_run(cmd, **kwargs):
                nonlocal call_count
                call_count += 1
                if call_count == 2:
                    return MagicMock(returncode=1, stdout="", stderr="corrupt")
                return MagicMock(
                    returncode=0,
                    stdout="; header\n1; TABLE public users postgres\n",
                    stderr="",
                )

            with (
                patch.object(backup_ops.settings, "backup_store", "local"),
                patch.object(backup_ops.settings, "backup_dir", str(d)),
                patch("subprocess.run", side_effect=_flaky_run),
            ):
                results = backup_ops.verify_recent_backups(3)

        assert len(results) == 3
        valid_flags = [r.valid for r in results]
        assert valid_flags.count(True) == 2
        assert valid_flags.count(False) == 1
