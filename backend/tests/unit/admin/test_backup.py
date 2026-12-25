"""Tests for the backup operations module.

These cover filename validation, path traversal defense, and list/delete
behavior against a temp directory. The actual pg_dump invocation is
deliberately not exercised here — the command-shape test (`_build_pg_dump_command`)
is where we assert on argv, and the subprocess boundary is tested via
an integration test in a separate file.
"""

from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import pytest

import backend.core.ops.backup as backup_ops

pytestmark = pytest.mark.unit


@pytest.fixture
def temp_backup_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point settings.backup_dir at a pytest tmp dir for each test."""
    monkeypatch.setattr(backup_ops.settings, "backup_store", "local")
    monkeypatch.setattr(backup_ops.settings, "backup_dir", str(tmp_path))
    # The row-security preflight connects to Postgres; its own tests cover it.
    monkeypatch.setattr(backup_ops, "_assert_dump_role_reads_every_row", lambda: None)
    return tmp_path


class TestListBackups:
    def test_empty_directory_returns_empty_list(self, temp_backup_dir: Path):
        assert backup_ops.list_backups() == []

    def test_creates_directory_if_missing(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
        nested = tmp_path / "does" / "not" / "exist"
        monkeypatch.setattr(backup_ops.settings, "backup_dir", str(nested))
        assert backup_ops.list_backups() == []
        assert nested.exists()

    def test_lists_only_dump_files(self, temp_backup_dir: Path):
        (temp_backup_dir / "lodge-20260407-100000.dump").write_bytes(b"x")
        (temp_backup_dir / "readme.txt").write_text("not a backup")
        (temp_backup_dir / ".hidden").write_text("not a backup")

        result = backup_ops.list_backups()

        assert len(result) == 1
        assert result[0].filename == "lodge-20260407-100000.dump"

    def test_ignores_subdirectories(self, temp_backup_dir: Path):
        (temp_backup_dir / "subdir").mkdir()
        (temp_backup_dir / "subdir" / "nested.dump").write_bytes(b"x")
        assert backup_ops.list_backups() == []

    def test_newest_first_ordering(self, temp_backup_dir: Path):
        a = temp_backup_dir / "lodge-a.dump"
        b = temp_backup_dir / "lodge-b.dump"
        a.write_bytes(b"1")
        b.write_bytes(b"2")
        # Force different mtimes so the sort is deterministic
        os.utime(a, (1000, 1000))
        os.utime(b, (2000, 2000))

        result = backup_ops.list_backups()

        assert [r.filename for r in result] == ["lodge-b.dump", "lodge-a.dump"]

    def test_populates_size_and_timestamp(self, temp_backup_dir: Path):
        path = temp_backup_dir / "lodge-sized.dump"
        path.write_bytes(b"hello world")
        os.utime(path, (1700000000, 1700000000))

        result = backup_ops.list_backups()

        assert result[0].size_bytes == len(b"hello world")
        assert result[0].created_at == datetime.fromtimestamp(1700000000, tz=timezone.utc)


class TestGetBackupPath:
    def test_returns_path_for_existing_file(self, temp_backup_dir: Path):
        (temp_backup_dir / "lodge-ok.dump").write_bytes(b"x")
        result = backup_ops.get_backup_path("lodge-ok.dump")
        assert result == temp_backup_dir / "lodge-ok.dump"

    def test_raises_on_missing_file(self, temp_backup_dir: Path):
        with pytest.raises(FileNotFoundError):
            backup_ops.get_backup_path("lodge-gone.dump")

    @pytest.mark.parametrize(
        "evil",
        [
            "../etc/passwd",
            "../../etc/passwd",
            "subdir/nested.dump",
            "back\\slash.dump",
            "..dump",
            "",
        ],
    )
    def test_rejects_path_traversal(self, temp_backup_dir: Path, evil: str):
        with pytest.raises(ValueError):
            backup_ops.get_backup_path(evil)

    def test_rejects_wrong_suffix(self, temp_backup_dir: Path):
        with pytest.raises(ValueError):
            backup_ops.get_backup_path("not-a-backup.txt")


class TestDeleteBackup:
    def test_removes_existing_file(self, temp_backup_dir: Path):
        path = temp_backup_dir / "lodge-del.dump"
        path.write_bytes(b"x")
        backup_ops.delete_backup("lodge-del.dump")
        assert not path.exists()

    def test_rejects_traversal(self, temp_backup_dir: Path):
        with pytest.raises(ValueError):
            backup_ops.delete_backup("../etc/passwd")

    def test_raises_on_missing(self, temp_backup_dir: Path):
        with pytest.raises(FileNotFoundError):
            backup_ops.delete_backup("lodge-nope.dump")


class TestSaveUploadedBackup:
    def test_writes_file_to_backup_dir(self, temp_backup_dir: Path):
        info = backup_ops.save_uploaded_backup("lodge-upload.dump", b"payload")
        assert info.filename == "lodge-upload.dump"
        assert info.size_bytes == 7
        assert (temp_backup_dir / "lodge-upload.dump").read_bytes() == b"payload"

    def test_rejects_traversal(self, temp_backup_dir: Path):
        with pytest.raises(ValueError):
            backup_ops.save_uploaded_backup("../boom.dump", b"x")

    def test_rejects_oversize(self, temp_backup_dir: Path, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setattr(backup_ops.settings, "max_backup_upload_bytes", 10)
        with pytest.raises(ValueError, match="too large"):
            backup_ops.save_uploaded_backup("lodge-big.dump", b"x" * 11)


@pytest.fixture(autouse=True)
def _no_separate_owner_url(monkeypatch: pytest.MonkeyPatch) -> None:
    # The harness points the owner URL at the test database; backup cases
    # exercise the fallback to ``database_url`` unless they set it.
    monkeypatch.setattr(backup_ops.settings, "database_migration_url", "")
    monkeypatch.setattr(backup_ops.settings, "backup_database_url", "")


class TestBuildPgDumpCommand:
    def test_dumps_as_the_backup_role_when_one_is_configured(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ):
        monkeypatch.setattr(
            backup_ops.settings,
            "database_migration_url",
            "postgresql://owner:owner-secret@db:5432/lodge",
        )
        monkeypatch.setattr(
            backup_ops.settings,
            "backup_database_url",
            "postgresql+asyncpg://lodge_backup:backup-secret@db:5432/lodge",
        )
        cmd, env = backup_ops._build_pg_dump_command(tmp_path / "out.dump")
        assert "lodge_backup" in cmd and "owner" not in cmd
        assert env["PGPASSWORD"] == "backup-secret"

    def test_dumps_as_the_schema_owner_when_a_separate_role_is_configured(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ):
        monkeypatch.setattr(
            backup_ops.settings, "database_url", "postgresql://lodge_app:app@db:5432/lodge"
        )
        monkeypatch.setattr(
            backup_ops.settings,
            "database_migration_url",
            "postgresql://owner:owner-secret@db:5432/lodge",
        )
        cmd, env = backup_ops._build_pg_dump_command(tmp_path / "out.dump")
        assert "owner" in cmd and "lodge_app" not in cmd
        assert env["PGPASSWORD"] == "owner-secret"

    def test_builds_expected_argv(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
        monkeypatch.setattr(
            backup_ops.settings,
            "database_url",
            "postgresql://alice:secret@db.example.org:5433/mydb",
        )
        monkeypatch.setattr(backup_ops.settings, "backup_pg_dump_bin", "pg_dump")
        output = tmp_path / "out.dump"

        cmd, env = backup_ops._build_pg_dump_command(output)

        assert cmd[0] == "pg_dump"
        assert "-h" in cmd and "db.example.org" in cmd
        assert "-p" in cmd and "5433" in cmd
        assert "-U" in cmd and "alice" in cmd
        assert "-d" in cmd and "mydb" in cmd
        assert "--format=custom" in cmd
        assert "--no-owner" in cmd
        assert "--no-acl" in cmd
        assert "--exclude-extension=postgis_tiger_geocoder" in cmd
        assert "--exclude-extension=postgis_topology" in cmd
        assert str(output) in cmd
        assert env["PGPASSWORD"] == "secret"

    def test_uses_configured_pg_dump_binary(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
        monkeypatch.setattr(
            backup_ops.settings,
            "database_url",
            "postgresql://alice:secret@db.example.org:5432/mydb",
        )
        monkeypatch.setattr(
            backup_ops.settings,
            "backup_pg_dump_bin",
            "/opt/postgres/17/bin/pg_dump",
        )

        cmd, _ = backup_ops._build_pg_dump_command(tmp_path / "out.dump")

        assert cmd[0] == "/opt/postgres/17/bin/pg_dump"

    def test_strips_asyncpg_driver_suffix(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
        monkeypatch.setattr(
            backup_ops.settings,
            "database_url",
            "postgresql+asyncpg://alice:secret@db.example.org:5432/mydb",
        )
        cmd, _ = backup_ops._build_pg_dump_command(tmp_path / "out.dump")
        assert "db.example.org" in cmd

    def test_defaults_port_when_omitted(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
        monkeypatch.setattr(
            backup_ops.settings,
            "database_url",
            "postgresql://alice:secret@db.example.org/mydb",
        )
        cmd, _ = backup_ops._build_pg_dump_command(tmp_path / "out.dump")
        assert "5432" in cmd

    def test_rejects_url_without_hostname(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
        monkeypatch.setattr(
            backup_ops.settings,
            "database_url",
            "postgresql:///mydb",
        )
        with pytest.raises(RuntimeError, match="hostname"):
            backup_ops._build_pg_dump_command(tmp_path / "out.dump")

    def test_rejects_url_without_database(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
        monkeypatch.setattr(
            backup_ops.settings,
            "database_url",
            "postgresql://alice:secret@db.example.org:5432/",
        )
        with pytest.raises(RuntimeError, match="database"):
            backup_ops._build_pg_dump_command(tmp_path / "out.dump")


class TestCreateBackupSubprocessFailure:
    """When pg_dump fails, any partial output file must be cleaned up."""

    def test_partial_file_cleaned_on_failure(
        self, temp_backup_dir: Path, monkeypatch: pytest.MonkeyPatch
    ):
        import subprocess

        monkeypatch.setattr(
            backup_ops.settings,
            "database_url",
            "postgresql://alice:secret@db.example.org:5432/mydb",
        )

        def fake_run(*_args, **_kwargs):
            # Simulate pg_dump writing a partial file before erroring
            for arg in _args[0]:
                if arg.startswith(str(temp_backup_dir)):
                    Path(arg).write_bytes(b"partial")
                    break
            raise subprocess.CalledProcessError(1, _args[0], stderr="pg_dump: oops secret")

        monkeypatch.setattr(backup_ops.subprocess, "run", fake_run)

        with pytest.raises(RuntimeError, match="pg_dump failed"):
            backup_ops.create_backup()

        # No .dump file should remain
        assert list(temp_backup_dir.glob("*.dump")) == []

    def test_password_redacted_in_error(
        self, temp_backup_dir: Path, monkeypatch: pytest.MonkeyPatch
    ):
        import subprocess

        monkeypatch.setattr(
            backup_ops.settings,
            "database_url",
            "postgresql://alice:supersecret@db.example.org:5432/mydb",
        )

        def fake_run(*_args, **_kwargs):
            raise subprocess.CalledProcessError(
                1,
                _args[0],
                stderr="pg_dump: cannot connect: password=supersecret rejected",
            )

        monkeypatch.setattr(backup_ops.subprocess, "run", fake_run)

        with patch.dict(os.environ, {}, clear=False):
            with pytest.raises(RuntimeError) as exc_info:
                backup_ops.create_backup()

        assert "supersecret" not in str(exc_info.value)
        assert "***" in str(exc_info.value)

    def test_error_remains_readable_when_database_url_has_no_password(
        self, temp_backup_dir: Path, monkeypatch: pytest.MonkeyPatch
    ):
        import subprocess

        monkeypatch.setattr(
            backup_ops.settings,
            "database_url",
            "postgresql://alice@db.example.org:5432/mydb",
        )

        def fake_run(*_args, **_kwargs):
            raise subprocess.CalledProcessError(
                1,
                _args[0],
                stderr=("pg_dump: error: server version: 17.10; pg_dump version: 14.15"),
            )

        monkeypatch.setattr(backup_ops.subprocess, "run", fake_run)

        with pytest.raises(RuntimeError) as exc_info:
            backup_ops.create_backup()

        message = str(exc_info.value)
        assert "server version: 17.10" in message
        assert "pg_dump version: 14.15" in message
        assert "***p***g***" not in message


class TestCreateBackupPreflight:
    def test_refused_preflight_stops_before_pg_dump_runs(
        self, temp_backup_dir: Path, monkeypatch: pytest.MonkeyPatch
    ):
        def refuse() -> None:
            raise RuntimeError("pg_dump role cannot read every row")

        def fail_run(*_args, **_kwargs):
            raise AssertionError("pg_dump must not start")

        monkeypatch.setattr(backup_ops, "_assert_dump_role_reads_every_row", refuse)
        monkeypatch.setattr(backup_ops.subprocess, "run", fail_run)

        with pytest.raises(RuntimeError, match="cannot read every row"):
            backup_ops.create_backup()

        assert list(temp_backup_dir.iterdir()) == []
