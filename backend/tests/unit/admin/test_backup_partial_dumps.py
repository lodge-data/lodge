"""Unit tests for crash-safe dumps and partial-file handling.

A deploy that restarts the scheduler mid-``pg_dump`` used to leave a truncated
file under its final ``lodge-*.dump`` name. Those leftovers shrank the size
estimate, so the reclaim freed nothing and the next dump died with "No space
left on device", forever. Dumps are now written as ``*.partial`` and renamed
only when complete, and only dumps with a completion marker are trusted.
"""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

import backend.core.ops.backup as backup_ops
import backend.core.ops.tasks.compliance.backup as scheduled_backup
from backend.core.ops.backup.store import LocalBackupStore

pytestmark = pytest.mark.unit

DAY = 86_400.0


@pytest.fixture
def backup_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(backup_ops.settings, "backup_store", "local")
    monkeypatch.setattr(backup_ops.settings, "backup_dir", str(tmp_path))
    monkeypatch.setattr(backup_ops.settings, "backup_timeout_seconds", 3600)
    monkeypatch.setattr(
        backup_ops.settings, "database_url", "postgresql://alice:pw@db.example.org:5432/mydb"
    )
    monkeypatch.setattr(backup_ops.settings, "database_migration_url", "")
    # The row-security preflight connects to Postgres; its own tests cover it.
    monkeypatch.setattr(backup_ops, "_assert_dump_role_reads_every_row", lambda: None)
    return tmp_path


def _write(path: Path, size: int, age_seconds: float) -> Path:
    path.write_bytes(b"\0" * size)
    mtime = time.time() - age_seconds
    os.utime(path, (mtime, mtime))
    return path


def _good(directory: Path, name: str, size: int, age_seconds: float) -> Path:
    path = _write(directory / name, size, age_seconds)
    LocalBackupStore(str(directory)).mark_complete(name, size)
    return path


def _output_arg(cmd: list[str]) -> Path:
    return Path(cmd[cmd.index("-f") + 1])


class TestCreateBackupWritesPartialThenRenames:
    def test_pg_dump_targets_partial_and_success_renames_atomically(
        self, backup_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        seen: dict[str, object] = {}

        def fake_run(cmd, **_kwargs):
            out = _output_arg(cmd)
            seen["target"] = out.name
            out.write_bytes(b"x" * 64)
            return MagicMock(returncode=0)

        monkeypatch.setattr(backup_ops.subprocess, "run", fake_run)
        replaced: list[tuple[str, str]] = []
        real_replace = os.replace

        def spy_replace(src, dst):
            replaced.append((Path(src).name, Path(dst).name))
            real_replace(src, dst)

        monkeypatch.setattr("backend.core.ops.backup.store.os.replace", spy_replace)

        info = backup_ops.create_backup()

        assert str(seen["target"]).endswith(".dump.partial")
        assert (backup_dir / info.filename).read_bytes() == b"x" * 64
        assert (info.filename + ".partial", info.filename) in replaced
        assert list(backup_dir.glob("*.partial")) == []
        assert [e.filename for e in backup_ops.list_complete_backups()] == [info.filename]

    def test_dump_is_not_visible_under_final_name_while_running(
        self, backup_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        during: dict[str, list[str]] = {}

        def fake_run(cmd, **_kwargs):
            _output_arg(cmd).write_bytes(b"half")
            during["listed"] = [e.filename for e in backup_ops.list_backups()]
            return MagicMock(returncode=0)

        monkeypatch.setattr(backup_ops.subprocess, "run", fake_run)
        backup_ops.create_backup()
        assert during["listed"] == []

    def test_failure_removes_partial_and_leaves_no_final_file(
        self, backup_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def fake_run(cmd, **_kwargs):
            _output_arg(cmd).write_bytes(b"half")
            raise subprocess.CalledProcessError(1, cmd, stderr="boom")

        monkeypatch.setattr(backup_ops.subprocess, "run", fake_run)
        with pytest.raises(RuntimeError, match="pg_dump failed"):
            backup_ops.create_backup()
        assert list(backup_dir.iterdir()) == []

    def test_timeout_removes_partial(
        self, backup_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def fake_run(cmd, **_kwargs):
            _output_arg(cmd).write_bytes(b"half")
            raise subprocess.TimeoutExpired(cmd, 1)

        monkeypatch.setattr(backup_ops.subprocess, "run", fake_run)
        with pytest.raises(RuntimeError, match="timed out"):
            backup_ops.create_backup()
        assert list(backup_dir.iterdir()) == []

    def test_unexpected_error_removes_partial(
        self, backup_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def fake_run(cmd, **_kwargs):
            _output_arg(cmd).write_bytes(b"half")
            raise KeyboardInterrupt

        monkeypatch.setattr(backup_ops.subprocess, "run", fake_run)
        with pytest.raises(KeyboardInterrupt):
            backup_ops.create_backup()
        assert list(backup_dir.iterdir()) == []


class TestSweepStalePartials:
    def test_killed_run_leaves_only_a_partial_that_the_next_run_sweeps(
        self, backup_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Simulate a process killed mid-dump: partial on disk, nothing else.
        stale = _write(backup_dir / "lodge-20260101-030000.dump.partial", 500, 2 * DAY)
        assert backup_ops.list_backups() == []
        assert backup_ops.list_complete_backups() == []

        removed = backup_ops.sweep_stale_partials()

        assert removed == [stale.name]
        assert not stale.exists()

    def test_create_backup_sweeps_before_dumping(
        self, backup_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        stale = _write(backup_dir / "lodge-20260101-030000.dump.partial", 500, 2 * DAY)
        existed_when_dump_started: list[bool] = []

        def fake_run(cmd, **_kwargs):
            existed_when_dump_started.append(stale.exists())
            _output_arg(cmd).write_bytes(b"ok")
            return MagicMock(returncode=0)

        monkeypatch.setattr(backup_ops.subprocess, "run", fake_run)
        backup_ops.create_backup()
        assert existed_when_dump_started == [False]

    def test_keeps_a_partial_that_may_belong_to_a_live_dump(self, backup_dir: Path) -> None:
        live = _write(backup_dir / "lodge-20260101-030000.dump.partial", 500, 60)
        assert backup_ops.sweep_stale_partials() == []
        assert live.exists()

    def test_removes_orphaned_markers_but_not_markers_with_a_dump(self, backup_dir: Path) -> None:
        kept = _good(backup_dir, "lodge-20260101-020000.dump", 100, 2 * DAY)
        orphan = backup_dir / "lodge-20260101-030000.dump.complete"
        orphan.write_text("{}")
        old = time.time() - 2 * DAY
        os.utime(orphan, (old, old))
        os.utime(
            backup_dir / "lodge-20260101-020000.dump.complete",
            (old, old),
        )

        removed = backup_ops.sweep_stale_partials()

        assert removed == [orphan.name]
        assert kept.exists()
        assert [e.filename for e in backup_ops.list_complete_backups()] == [kept.name]

    def test_noop_for_remote_store(self, monkeypatch: pytest.MonkeyPatch) -> None:
        with patch.object(backup_ops, "get_backup_store", return_value=MagicMock()):
            assert backup_ops.sweep_stale_partials() == []


class TestCompletenessSignal:
    def test_size_mismatch_makes_a_marked_dump_unverified(self, backup_dir: Path) -> None:
        path = _good(backup_dir, "lodge-20260101-030000.dump", 100, DAY)
        path.write_bytes(b"\0" * 40)  # truncated after the fact
        assert backup_ops.list_complete_backups() == []
        assert backup_ops.unverified_backup_filenames() == [path.name]

    def test_corrupt_marker_is_unverified(self, backup_dir: Path) -> None:
        path = _write(backup_dir / "lodge-20260101-030000.dump", 100, DAY)
        (backup_dir / (path.name + ".complete")).write_text("not json")
        assert backup_ops.list_complete_backups() == []

    def test_delete_removes_the_marker_too(self, backup_dir: Path) -> None:
        _good(backup_dir, "lodge-20260101-030000.dump", 100, DAY)
        backup_ops.delete_backup("lodge-20260101-030000.dump")
        assert list(backup_dir.iterdir()) == []

    def test_uploads_are_marked_complete(self, backup_dir: Path) -> None:
        info = backup_ops.save_uploaded_backup("lodge-upload.dump", b"payload")
        assert [e.filename for e in backup_ops.list_complete_backups()] == [info.filename]
        assert list(backup_dir.glob("*.partial")) == []

    def test_adoption_requires_matching_name_and_size(self, backup_dir: Path) -> None:
        whole = _write(backup_dir / "lodge-20260101-030000.dump", 100, DAY)
        truncated = _write(backup_dir / "lodge-20260101-020000.dump", 40, 2 * DAY)
        unrecorded = _write(backup_dir / "lodge-20260101-010000.dump", 100, 3 * DAY)

        adopted = backup_ops.adopt_recorded_backups(
            {whole.name: {100}, truncated.name: {100}}  # the truncated file is not 100 bytes
        )

        assert adopted == [whole.name]
        assert set(backup_ops.unverified_backup_filenames()) == {truncated.name, unrecorded.name}


class TestEstimateIgnoresPartialsAndUnverifiedFiles:
    def test_legacy_partials_under_final_names_do_not_set_the_estimate(
        self, backup_dir: Path
    ) -> None:
        # The wedge: three small truncated leftovers newer than the real dumps.
        _write(backup_dir / "lodge-20260105-030000.dump", 85, 1 * DAY)
        _write(backup_dir / "lodge-20260104-030000.dump", 47, 2 * DAY)
        _write(backup_dir / "lodge-20260103-030000.dump", 79, 3 * DAY)
        _write(backup_dir / "lodge-20260104-030000.dump.partial", 90, 2 * DAY)
        _good(backup_dir, "lodge-20260102-030000.dump", 250, 4 * DAY)
        _good(backup_dir, "lodge-20260101-030000.dump", 240, 5 * DAY)

        assert backup_ops.estimate_next_backup_bytes() == int(250 * 1.25)

    def test_zero_when_only_unverified_files_exist(self, backup_dir: Path) -> None:
        _write(backup_dir / "lodge-20260105-030000.dump", 85, DAY)
        assert backup_ops.estimate_next_backup_bytes() == 0


class TestReclaimDeletesUnverifiedFirstAndKeepsTheNewestGoodDump:
    def test_partials_go_before_any_good_dump(self, backup_dir: Path) -> None:
        _good(backup_dir, "lodge-20260103-030000.dump", 100, 1 * DAY)
        _good(backup_dir, "lodge-20260102-030000.dump", 100, 2 * DAY)
        _good(backup_dir, "lodge-20260101-030000.dump", 100, 3 * DAY)
        # Older than every good dump AND newer than them: order must not matter.
        _write(backup_dir / "lodge-20251201-030000.dump", 30, 30 * DAY)
        _write(backup_dir / "lodge-20260104-030000.dump", 20, 12 * 3600)

        # Needs 125, 10 free: both unverified (50 total) are not enough alone,
        # so the oldest good dump must follow, and only that one.
        with patch.object(backup_ops, "free_space_bytes", return_value=10):
            deleted = backup_ops.reclaim_space_for_backup()

        assert deleted[:2] == ["lodge-20251201-030000.dump", "lodge-20260104-030000.dump"]
        assert deleted[2:] == ["lodge-20260101-030000.dump"]
        assert (backup_dir / "lodge-20260103-030000.dump").exists()
        assert (backup_dir / "lodge-20260102-030000.dump").exists()

    def test_deletes_only_unverified_when_that_is_enough(self, backup_dir: Path) -> None:
        _good(backup_dir, "lodge-20260102-030000.dump", 100, 2 * DAY)
        _good(backup_dir, "lodge-20260101-030000.dump", 100, 3 * DAY)
        _write(backup_dir / "lodge-20260103-030000.dump", 500, DAY)

        with patch.object(backup_ops, "free_space_bytes", return_value=0):
            deleted = backup_ops.reclaim_space_for_backup()

        assert deleted == ["lodge-20260103-030000.dump"]
        assert len(list(backup_dir.glob("*.dump"))) == 2

    def test_never_deletes_the_newest_good_dump_even_with_no_room(self, backup_dir: Path) -> None:
        newest = _good(backup_dir, "lodge-20260102-030000.dump", 100, 1 * DAY)
        older = _good(backup_dir, "lodge-20260101-030000.dump", 100, 2 * DAY)

        with patch.object(backup_ops, "free_space_bytes", return_value=0):
            deleted = backup_ops.reclaim_space_for_backup()

        assert deleted == []
        assert newest.exists() and older.exists()

        with patch.object(backup_ops, "free_space_bytes", return_value=0):
            assert backup_ops.reclaim_space_for_backup(min_retained=1) == [older.name]
        assert newest.exists()

    def test_recently_modified_unverified_file_is_not_touched(self, backup_dir: Path) -> None:
        _good(backup_dir, "lodge-20260102-030000.dump", 100, 2 * DAY)
        _good(backup_dir, "lodge-20260101-030000.dump", 100, 3 * DAY)
        busy = _write(backup_dir / "lodge-20260103-030000.dump", 500, 30)

        with patch.object(backup_ops, "free_space_bytes", return_value=0):
            deleted = backup_ops.reclaim_space_for_backup()

        assert busy.name not in deleted
        assert busy.exists()

    def test_reclaim_estimate_is_not_fooled_by_partials(self, backup_dir: Path) -> None:
        """Real dumps ~250 need 312; partials of 85 would have estimated 106."""
        _good(backup_dir, "lodge-20260101-030000.dump", 250, 5 * DAY)
        _good(backup_dir, "lodge-20251231-030000.dump", 250, 6 * DAY)
        _good(backup_dir, "lodge-20251230-030000.dump", 250, 7 * DAY)
        for day, size in (("0105", 85), ("0104", 47), ("0103", 79)):
            _write(backup_dir / f"lodge-2026{day}-030000.dump", size, 3 * DAY)

        with patch.object(backup_ops, "free_space_bytes", return_value=150):
            deleted = backup_ops.reclaim_space_for_backup()

        assert len(deleted) == 3
        assert set(deleted) == {
            "lodge-20260105-030000.dump",
            "lodge-20260104-030000.dump",
            "lodge-20260103-030000.dump",
        }
        assert len(list(backup_dir.glob("*.dump"))) == 3


class TestRetentionIgnoresUnverifiedFiles:
    def test_leftovers_do_not_push_good_dumps_out_of_the_window(self, backup_dir: Path) -> None:
        good = [
            _good(backup_dir, "lodge-20260101-030000.dump", 100, 5 * DAY),
            _good(backup_dir, "lodge-20260102-030000.dump", 100, 4 * DAY),
        ]
        _write(backup_dir / "lodge-20260104-030000.dump", 10, 1 * DAY)
        _write(backup_dir / "lodge-20260103-030000.dump", 10, 2 * DAY)

        assert backup_ops.apply_retention(2) == []
        assert all(p.exists() for p in good)

    def test_unverified_files_older_than_the_kept_window_are_purged(self, backup_dir: Path) -> None:
        _good(backup_dir, "lodge-20260103-030000.dump", 100, 1 * DAY)
        _good(backup_dir, "lodge-20260102-030000.dump", 100, 2 * DAY)
        _write(backup_dir / "lodge-20260101-030000.dump", 10, 3 * DAY)
        newer_unverified = _write(backup_dir / "lodge-20260104-030000.dump", 10, 3600)

        deleted = backup_ops.apply_retention(2)

        assert deleted == ["lodge-20260101-030000.dump"]
        assert newer_unverified.exists()

    def test_deletes_nothing_when_no_dump_is_verified(self, backup_dir: Path) -> None:
        old = _write(backup_dir / "lodge-20260101-030000.dump", 10, 3 * DAY)
        assert backup_ops.apply_retention(1) == []
        assert old.exists()


class TestScheduledTaskAdoptsAndSweeps:
    def test_adopts_recorded_dumps_sweeps_and_reclaims_in_order(
        self, backup_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        recorded = _write(backup_dir / "lodge-20260102-030000.dump", 100, 2 * DAY)
        _write(backup_dir / "lodge-20260103-030000.dump", 30, DAY)  # truncated, no event
        _write(backup_dir / "lodge-20260103-030000.dump.partial", 30, DAY)
        order: list[str] = []

        session = MagicMock()
        session.execute.return_value.all.return_value = [
            (recorded.name, {"size_bytes": 100}),
            (recorded.name, {"size_bytes": True}),
            (None, {"size_bytes": 5}),
        ]
        monkeypatch.setattr(scheduled_backup, "_get_retention_count", lambda _s: 7)
        monkeypatch.setattr(scheduled_backup, "record_event", MagicMock())
        monkeypatch.setattr(
            scheduled_backup.backup_ops,
            "sweep_stale_partials",
            lambda: order.append("sweep") or [],
        )
        monkeypatch.setattr(
            scheduled_backup.backup_ops,
            "reclaim_space_for_backup",
            lambda: order.append("reclaim") or [],
        )
        monkeypatch.setattr(
            scheduled_backup.backup_ops,
            "create_backup",
            lambda: order.append("dump") or MagicMock(filename="x.dump", size_bytes=1),
        )
        monkeypatch.setattr(scheduled_backup.backup_ops, "apply_retention", lambda n: [])

        scheduled_backup.run_scheduled_backup(session)

        assert order == ["sweep", "reclaim", "dump"]
        assert [e.filename for e in backup_ops.list_complete_backups()] == [recorded.name]

    def test_adoption_failure_does_not_stop_the_backup(
        self, backup_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _write(backup_dir / "lodge-20260102-030000.dump", 100, 2 * DAY)
        session = MagicMock()
        session.execute.side_effect = RuntimeError("db down")
        monkeypatch.setattr(scheduled_backup, "_get_retention_count", lambda _s: 7)
        monkeypatch.setattr(scheduled_backup, "record_event", MagicMock())
        create = MagicMock(return_value=MagicMock(filename="x.dump", size_bytes=1))
        monkeypatch.setattr(scheduled_backup.backup_ops, "create_backup", create)
        monkeypatch.setattr(scheduled_backup.backup_ops, "apply_retention", lambda n: [])

        scheduled_backup.run_scheduled_backup(session)

        create.assert_called_once()
        session.rollback.assert_called()
