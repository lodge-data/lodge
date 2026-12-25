"""AzureBackupStore against an in-memory fake of the Azure container client.

The fake models the one property the design relies on: staged blocks are
invisible until ``commit_block_list`` runs, so a dump that never commits never
becomes a blob. pg_dump and pg_restore are stand-in Python processes, so the
real pipe, kill, and timeout paths run.
"""

from __future__ import annotations

import io
import os
import stat
import sys
from collections import namedtuple
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

import pytest
from azure.core.exceptions import HttpResponseError, ResourceNotFoundError

import backend.core.ops.backup as backup_ops
import backend.core.ops.backup.store as store_module
from backend.core.ops.backup.store import (
    AZURE_COMPLETE_METADATA,
    AZURE_SIZE_METADATA,
    AzureBackupStore,
    BackupStorageError,
)
from backend.scripts.ops import backup_fetch

ACCOUNT_URL = "https://lodgetest.blob.core.windows.net"
_DiskUsage = namedtuple("_DiskUsage", "total used free")


class _Props:
    def __init__(self, name: str, size: int, metadata: dict[str, str], created: datetime) -> None:
        self.name = name
        self.size = size
        self.metadata = metadata
        self.creation_time = created
        self.last_modified = created


class _Downloader:
    def __init__(self, data: bytes, chunk: int = 3) -> None:
        self._data = data
        self._chunk = chunk
        self.size = len(data)

    def chunks(self) -> Iterator[bytes]:
        for start in range(0, len(self._data), self._chunk):
            yield self._data[start : start + self._chunk]

    def readall(self) -> bytes:
        return self._data


class _FakeContainer:
    def __init__(self) -> None:
        self.blobs: dict[str, tuple[bytes, dict[str, str], datetime]] = {}
        self.staged: dict[str, dict[str, bytes]] = {}
        self.stage_calls: list[dict[str, Any]] = []
        self.commits: list[dict[str, Any]] = []
        self.fail_stage_at: int | None = None
        self.clock = datetime(2026, 10, 1, tzinfo=timezone.utc)

    def put(self, name: str, data: bytes, metadata: dict[str, str], created: datetime) -> None:
        self.blobs[name] = (data, metadata, created)

    def put_complete(self, name: str, data: bytes, created: datetime) -> None:
        self.put(
            name,
            data,
            {AZURE_COMPLETE_METADATA: "true", AZURE_SIZE_METADATA: str(len(data))},
            created,
        )

    def get_blob_client(self, name: str) -> "_FakeBlob":
        return _FakeBlob(self, name)

    def list_blobs(self, include: list[str] | None = None) -> Iterator[_Props]:
        assert include == ["metadata"]
        for name, (data, metadata, created) in list(self.blobs.items()):
            yield _Props(name, len(data), dict(metadata), created)


class _FakeBlob:
    def __init__(self, container: _FakeContainer, name: str) -> None:
        self._c = container
        self._name = name

    def stage_block(self, *, block_id: str, data: bytes, length: int, **kwargs: Any) -> None:
        assert length == len(data)
        index = len(self._c.stage_calls)
        if self._c.fail_stage_at is not None and index >= self._c.fail_stage_at:
            raise HttpResponseError(message="simulated upload failure")
        self._c.stage_calls.append({"block_id": block_id, "size": len(data), **kwargs})
        self._c.staged.setdefault(self._name, {})[block_id] = bytes(data)

    def commit_block_list(self, blocks: list[Any], **kwargs: Any) -> None:
        staged = self._c.staged.pop(self._name, {})
        data = b"".join(staged[block.id] for block in blocks)
        self._c.clock += timedelta(minutes=1)
        self._c.put(self._name, data, dict(kwargs["metadata"]), self._c.clock)
        self._c.commits.append({"name": self._name, **kwargs})

    def _get(self) -> tuple[bytes, dict[str, str], datetime]:
        if self._name not in self._c.blobs:
            raise ResourceNotFoundError(message="BlobNotFound")
        return self._c.blobs[self._name]

    def get_blob_properties(self, **kwargs: Any) -> _Props:
        data, metadata, created = self._get()
        return _Props(self._name, len(data), metadata, created)

    def download_blob(self, **kwargs: Any) -> _Downloader:
        return _Downloader(self._get()[0])

    def delete_blob(self, **kwargs: Any) -> None:
        self._get()
        del self._c.blobs[self._name]


@pytest.fixture
def container() -> _FakeContainer:
    return _FakeContainer()


@pytest.fixture
def store(container: _FakeContainer) -> AzureBackupStore:
    return AzureBackupStore(
        account_url=ACCOUNT_URL, container="db-backups", container_client=container
    )


@pytest.fixture
def small_blocks(monkeypatch: pytest.MonkeyPatch) -> int:
    monkeypatch.setattr(store_module, "AZURE_BLOCK_BYTES", 4)
    return 4


@pytest.fixture
def azure_selected(monkeypatch: pytest.MonkeyPatch, store: AzureBackupStore) -> AzureBackupStore:
    monkeypatch.setattr(backup_ops, "get_backup_store", lambda: store)
    monkeypatch.setattr(store_module, "get_backup_store", lambda: store)
    monkeypatch.setattr(backup_fetch, "get_backup_store", lambda: store)
    return store


def _no_commit_expected() -> None:
    raise AssertionError("before_commit should not run")


# --- construction -------------------------------------------------------------


@pytest.mark.parametrize(
    ("account_url", "container_name", "message"),
    [
        ("", "db-backups", "ACCOUNT_URL is required"),
        ("http://lodgetest.blob.core.windows.net", "db-backups", "bare https"),
        ("https://lodgetest.blob.core.windows.net/?sv=2024&sig=secret", "db-backups", "bare"),
        ("https://user:pw@lodgetest.blob.core.windows.net", "db-backups", "bare"),
        ("https://example.com", "db-backups", "bare"),
        (ACCOUNT_URL, "", "CONTAINER"),
        (ACCOUNT_URL, "DB_Backups", "CONTAINER"),
        (ACCOUNT_URL, "db--backups", "CONTAINER"),
    ],
)
def test_construction_rejects_bad_settings(
    container: _FakeContainer, account_url: str, container_name: str, message: str
) -> None:
    with pytest.raises(BackupStorageError, match=message):
        AzureBackupStore(
            account_url=account_url, container=container_name, container_client=container
        )


def test_factory_selects_azure_and_validates(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = store_module.settings
    monkeypatch.setattr(settings, "backup_store", "azure")
    monkeypatch.setattr(settings, "backup_azure_container", "db-backups")
    store_module._azure_backup_store.cache_clear()
    try:
        monkeypatch.setattr(settings, "backup_azure_account_url", "")
        with pytest.raises(BackupStorageError, match="ACCOUNT_URL is required"):
            store_module.get_backup_store()

        monkeypatch.setattr(settings, "backup_azure_account_url", ACCOUNT_URL)
        first = store_module.get_backup_store()
        assert isinstance(first, AzureBackupStore)
        assert store_module.get_backup_store() is first
    finally:
        store_module._azure_backup_store.cache_clear()


# --- streaming upload ---------------------------------------------------------


def test_save_stream_stages_blocks_and_commits_once_with_metadata_and_hot_tier(
    store: AzureBackupStore, container: _FakeContainer, small_blocks: int, tmp_path: Path
) -> None:
    source = tmp_path / "in.bin"
    source.write_bytes(b"PGDMP-0123456789")
    checked: list[bool] = []

    with open(source, "rb") as handle:
        info = store.save_stream(
            "lodge-a.dump", handle, before_commit=lambda: checked.append(container.commits == [])
        )

    assert checked == [True], "before_commit must run before the commit"
    assert [call["size"] for call in container.stage_calls] == [4, 4, 4, 4]
    ids = [call["block_id"] for call in container.stage_calls]
    assert len(set(ids)) == 4 and len({len(block_id) for block_id in ids}) == 1
    assert all(call["validate_content"] is True for call in container.stage_calls)
    assert len(container.commits) == 1
    commit = container.commits[0]
    assert commit["standard_blob_tier"] == "Hot"
    assert commit["metadata"] == {AZURE_COMPLETE_METADATA: "true", AZURE_SIZE_METADATA: "16"}
    assert container.blobs["lodge-a.dump"][0] == b"PGDMP-0123456789"
    assert (info.filename, info.size_bytes) == ("lodge-a.dump", 16)
    assert [entry.filename for entry in store.list_complete()] == ["lodge-a.dump"]


def test_failed_before_commit_leaves_no_blob(
    store: AzureBackupStore, container: _FakeContainer, small_blocks: int
) -> None:
    def _fail() -> None:
        raise RuntimeError("pg_dump failed: boom")

    with pytest.raises(RuntimeError, match="boom"):
        store.save_stream("lodge-a.dump", io.BytesIO(b"PGDMP-partial"), before_commit=_fail)

    assert container.commits == []
    assert container.blobs == {}
    assert container.staged["lodge-a.dump"], "blocks stay uncommitted for Azure to expire"
    assert store.list() == []


def test_upload_error_mid_stream_raises_storage_error_without_commit(
    store: AzureBackupStore, container: _FakeContainer, small_blocks: int
) -> None:
    container.fail_stage_at = 1
    with pytest.raises(BackupStorageError, match="Azure upload failed"):
        store.save_stream(
            "lodge-a.dump", io.BytesIO(b"PGDMP-0123"), before_commit=_no_commit_expected
        )
    assert container.commits == []
    assert store.list() == []


def test_save_bytes_and_save_file_publish_complete_blobs(
    store: AzureBackupStore, container: _FakeContainer, tmp_path: Path
) -> None:
    store.save_bytes("lodge-up.dump", b"PGDMP-up")
    source = tmp_path / "f.dump"
    source.write_bytes(b"PGDMP-file")
    store.save_file("lodge-file.dump", source)

    assert container.blobs["lodge-up.dump"][0] == b"PGDMP-up"
    assert container.blobs["lodge-file.dump"][0] == b"PGDMP-file"
    assert {entry.filename for entry in store.list_complete()} == {
        "lodge-up.dump",
        "lodge-file.dump",
    }


# --- listing and completeness -------------------------------------------------


def test_list_complete_trusts_only_matching_metadata(
    store: AzureBackupStore, container: _FakeContainer
) -> None:
    day = datetime(2026, 10, 1, tzinfo=timezone.utc)
    container.put_complete("lodge-good.dump", b"PGDMP-good", day + timedelta(days=3))
    container.put("lodge-none.dump", b"PGDMP-none", {}, day + timedelta(days=2))
    container.put(
        "lodge-short.dump",
        b"PGDMP",
        {AZURE_COMPLETE_METADATA: "true", AZURE_SIZE_METADATA: "999"},
        day + timedelta(days=1),
    )
    container.put("lodge-false.dump", b"x", {AZURE_COMPLETE_METADATA: "false"}, day)
    container.put_complete("nested/lodge-n.dump", b"n", day)
    container.put_complete("notes.txt", b"n", day)

    assert [entry.filename for entry in store.list()] == [
        "lodge-good.dump",
        "lodge-none.dump",
        "lodge-short.dump",
        "lodge-false.dump",
    ]
    assert [entry.filename for entry in store.list_complete()] == ["lodge-good.dump"]
    assert store.list()[0].size_bytes == len(b"PGDMP-good")


def test_delete_removes_blob_and_missing_raises_file_not_found(
    store: AzureBackupStore, container: _FakeContainer
) -> None:
    container.put_complete("lodge-a.dump", b"PGDMP", container.clock)
    store.delete("lodge-a.dump")
    assert container.blobs == {}
    with pytest.raises(FileNotFoundError):
        store.delete("lodge-a.dump")


def test_list_failure_maps_to_storage_error(
    store: AzureBackupStore, container: _FakeContainer
) -> None:
    def _boom(include: list[str] | None = None) -> Iterator[_Props]:
        raise HttpResponseError(message="AuthorizationPermissionMismatch")

    container.list_blobs = _boom  # type: ignore[method-assign]
    with pytest.raises(BackupStorageError, match="Azure list failed"):
        store.list()


# --- reading back -------------------------------------------------------------


def test_read_bytes_open_stream_and_local_path_round_trip(
    store: AzureBackupStore, container: _FakeContainer
) -> None:
    container.put_complete("lodge-a.dump", b"PGDMP-0123456789", container.clock)
    progress: list[tuple[int, int | None]] = []

    assert store.read_bytes("lodge-a.dump") == b"PGDMP-0123456789"
    assert b"".join(store.open_stream("lodge-a.dump")) == b"PGDMP-0123456789"
    with store.local_path(
        "lodge-a.dump", progress_callback=lambda c, t: progress.append((c, t))
    ) as path:
        assert path.read_bytes() == b"PGDMP-0123456789"
        kept = path
    assert not kept.exists(), "the temporary download is removed afterwards"
    assert progress[-1] == (16, 16)


def test_missing_blob_raises_file_not_found_before_streaming(store: AzureBackupStore) -> None:
    with pytest.raises(FileNotFoundError):
        store.open_stream("lodge-missing.dump")
    with pytest.raises(FileNotFoundError):
        store.read_bytes("lodge-missing.dump")
    with pytest.raises(FileNotFoundError):
        with store.local_path("lodge-missing.dump"):
            pass


def test_local_path_refuses_when_the_download_would_not_fit(
    store: AzureBackupStore, container: _FakeContainer, monkeypatch: pytest.MonkeyPatch
) -> None:
    container.put_complete("lodge-a.dump", b"PGDMP-0123456789", container.clock)
    monkeypatch.setattr(store_module.shutil, "disk_usage", lambda path: _DiskUsage(100, 90, 10))
    with pytest.raises(BackupStorageError, match="Not enough free space"):
        with store.local_path("lodge-a.dump"):
            pass


# --- store-aware housekeeping and retention -----------------------------------


def test_local_only_housekeeping_is_a_no_op_for_azure(
    azure_selected: AzureBackupStore, container: _FakeContainer
) -> None:
    container.put("lodge-old.dump", b"PGDMP", {}, container.clock)
    assert backup_ops.free_space_bytes() is None
    assert backup_ops.reclaim_space_for_backup() == []
    assert backup_ops.sweep_stale_partials() == []
    assert backup_ops.unverified_backup_filenames() == []
    assert backup_ops.adopt_recorded_backups({"lodge-old.dump": {5}}) == []
    assert "lodge-old.dump" in container.blobs


def test_retention_keeps_newest_complete_and_deletes_oldest_first(
    azure_selected: AzureBackupStore, container: _FakeContainer
) -> None:
    day = datetime(2026, 10, 1, tzinfo=timezone.utc)
    for offset in range(5):
        container.put_complete(f"lodge-{offset}.dump", b"PGDMP", day + timedelta(days=offset))
    # Unverified and older than the oldest kept dump: superseded, deleted too.
    container.put("lodge-stray.dump", b"PG", {}, day - timedelta(days=1))

    deleted = backup_ops.apply_retention(3)

    assert deleted == ["lodge-1.dump", "lodge-0.dump", "lodge-stray.dump"]
    assert sorted(container.blobs) == ["lodge-2.dump", "lodge-3.dump", "lodge-4.dump"]


def test_retention_touches_nothing_while_the_window_is_not_full(
    azure_selected: AzureBackupStore, container: _FakeContainer
) -> None:
    day = datetime(2026, 10, 1, tzinfo=timezone.utc)
    container.put_complete("lodge-1.dump", b"PGDMP", day)
    container.put("lodge-stray.dump", b"PG", {}, day - timedelta(days=1))

    assert backup_ops.apply_retention(7) == []
    assert sorted(container.blobs) == ["lodge-1.dump", "lodge-stray.dump"]


# --- create_backup streams pg_dump --------------------------------------------


def _fake_pg_dump(monkeypatch: pytest.MonkeyPatch, code: str, password: str = "") -> None:
    def _build(output_path: Path | None) -> tuple[list[str], dict[str, str]]:
        assert output_path is None, "the Azure path must dump to stdout"
        env = dict(os.environ)
        if password:
            env["PGPASSWORD"] = password
        return [sys.executable, "-c", code], env

    monkeypatch.setattr(backup_ops, "_build_pg_dump_command", _build)
    # The row-security preflight connects to Postgres; its own tests cover it.
    monkeypatch.setattr(backup_ops, "_assert_dump_role_reads_every_row", lambda: None)


def test_create_backup_streams_pg_dump_and_commits_on_success(
    azure_selected: AzureBackupStore,
    container: _FakeContainer,
    small_blocks: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _fake_pg_dump(monkeypatch, "import sys; sys.stdout.buffer.write(b'PGDMP' + b'x' * 30)")

    info = backup_ops.create_backup()

    assert info.filename.startswith("lodge-") and info.filename.endswith(".dump")
    assert info.size_bytes == 35
    assert container.blobs[info.filename][0] == b"PGDMP" + b"x" * 30
    assert [entry.filename for entry in azure_selected.list_complete()] == [info.filename]


def test_create_backup_failure_commits_nothing_and_redacts_password(
    azure_selected: AzureBackupStore,
    container: _FakeContainer,
    small_blocks: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _fake_pg_dump(
        monkeypatch,
        "import sys; sys.stdout.buffer.write(b'PGDMP' * 4); sys.stdout.flush();"
        "sys.stderr.write('connection failed for s3cr3t-pw'); sys.exit(1)",
        password="s3cr3t-pw",
    )

    with pytest.raises(RuntimeError) as excinfo:
        backup_ops.create_backup()

    assert "pg_dump failed" in str(excinfo.value)
    assert "s3cr3t-pw" not in str(excinfo.value) and "***" in str(excinfo.value)
    assert container.commits == [] and container.blobs == {}
    assert container.stage_calls, "data was staged, but never committed"


def test_create_backup_killed_pg_dump_commits_nothing(
    azure_selected: AzureBackupStore,
    container: _FakeContainer,
    small_blocks: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _fake_pg_dump(
        monkeypatch,
        "import os, signal, sys; sys.stdout.buffer.write(b'PGDMP' * 4); sys.stdout.flush();"
        "os.kill(os.getpid(), signal.SIGKILL)",
    )

    with pytest.raises(RuntimeError, match="pg_dump failed"):
        backup_ops.create_backup()
    assert container.commits == [] and container.blobs == {}


def test_create_backup_timeout_kills_pg_dump_and_commits_nothing(
    azure_selected: AzureBackupStore,
    container: _FakeContainer,
    small_blocks: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(backup_ops.settings, "backup_timeout_seconds", 1)
    _fake_pg_dump(
        monkeypatch,
        "import sys, time; sys.stdout.buffer.write(b'PGDMP' * 4); sys.stdout.flush();"
        "time.sleep(60)",
    )

    with pytest.raises(RuntimeError, match="timed out"):
        backup_ops.create_backup()
    assert container.commits == [] and container.blobs == {}


def test_create_backup_upload_failure_stops_pg_dump(
    azure_selected: AzureBackupStore,
    container: _FakeContainer,
    small_blocks: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    container.fail_stage_at = 2
    # Writes forever: the run can only end because the upload error kills it.
    _fake_pg_dump(
        monkeypatch,
        "import sys\nwhile True:\n    sys.stdout.buffer.write(b'x' * 4096)",
    )

    with pytest.raises(BackupStorageError, match="Azure upload failed"):
        backup_ops.create_backup()
    assert container.commits == [] and container.blobs == {}


# --- verification streams into pg_restore -------------------------------------


def _fake_pg_restore(tmp_path: Path, body: str) -> str:
    script = tmp_path / "pg_restore"
    script.write_text(f"#!{sys.executable}\n{body}\n")
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    return str(script)


def test_verify_streams_azure_dump_into_pg_restore_and_stops_early(
    azure_selected: AzureBackupStore,
    container: _FakeContainer,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Bigger than the bytes the fake reads, so the writer hits a closed pipe.
    container.put_complete("lodge-a.dump", b"PGDMP" + b"x" * 2_000_000, container.clock)
    monkeypatch.setattr(
        backup_ops.settings,
        "backup_pg_restore_bin",
        _fake_pg_restore(
            tmp_path,
            "import sys\n"
            "assert sys.argv[1:] == ['--list']\n"
            "assert sys.stdin.buffer.read(5) == b'PGDMP'\n"
            "print(';\\n; Archive created\\n1; 2 TABLE public a\\n2; 3 TABLE public b')",
        ),
    )

    result = backup_ops.verify_backup("lodge-a.dump")

    assert result.valid is True, result.error
    assert result.object_count == 2


def test_verify_reports_pg_restore_failure_for_azure_dump(
    azure_selected: AzureBackupStore,
    container: _FakeContainer,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    container.put_complete("lodge-a.dump", b"garbage", container.clock)
    monkeypatch.setattr(
        backup_ops.settings,
        "backup_pg_restore_bin",
        _fake_pg_restore(
            tmp_path,
            "import sys\nsys.stdin.buffer.read(1)\n"
            "sys.stderr.write('pg_restore: error: input file is not a valid archive')\n"
            "sys.exit(1)",
        ),
    )

    result = backup_ops.verify_backup("lodge-a.dump")

    assert result.valid is False
    assert "valid archive" in (result.error or "")


def test_verify_times_out_a_stuck_pg_restore(
    azure_selected: AzureBackupStore,
    container: _FakeContainer,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    container.put_complete("lodge-a.dump", b"PGDMP", container.clock)
    monkeypatch.setattr(backup_ops, "_VERIFY_TIMEOUT_SECONDS", 1)
    monkeypatch.setattr(
        backup_ops.settings,
        "backup_pg_restore_bin",
        _fake_pg_restore(tmp_path, "import time\ntime.sleep(60)"),
    )

    result = backup_ops.verify_backup("lodge-a.dump")

    assert result.valid is False
    assert "timed out" in (result.error or "")


def test_verify_missing_pg_restore_and_missing_backup(
    azure_selected: AzureBackupStore,
    container: _FakeContainer,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    container.put_complete("lodge-a.dump", b"PGDMP", container.clock)
    monkeypatch.setattr(backup_ops.settings, "backup_pg_restore_bin", str(tmp_path / "absent"))

    assert backup_ops.verify_backup("lodge-a.dump").error == "pg_restore binary not found"
    with pytest.raises(FileNotFoundError):
        backup_ops.verify_backup("lodge-missing.dump")


# --- operator fetch CLI -------------------------------------------------------


def test_fetch_cli_lists_and_copies_complete_backups(
    azure_selected: AzureBackupStore,
    container: _FakeContainer,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    container.put_complete("lodge-a.dump", b"PGDMP-0123456789", container.clock)
    container.put("lodge-b.dump", b"PGDMP", {}, container.clock - timedelta(days=1))

    assert backup_fetch.main(["--list"]) == 0
    listing = capsys.readouterr().out.splitlines()
    assert [line.split("\t")[0] for line in listing] == ["lodge-a.dump", "lodge-b.dump"]
    assert listing[0].endswith("complete") and listing[1].endswith("unverified")

    output = tmp_path / "restore.dump"
    assert backup_fetch.main(["lodge-a.dump", "--output", str(output)]) == 0
    assert output.read_bytes() == b"PGDMP-0123456789"
    assert not (tmp_path / "restore.dump.partial").exists()

    assert backup_fetch.main(["lodge-b.dump", "--output", str(tmp_path / "b.dump")]) == 1
    assert backup_fetch.main(["../etc.dump", "--output", str(tmp_path / "c.dump")]) == 1
    assert not (tmp_path / "b.dump").exists()


def test_fetch_cli_refuses_when_destination_is_too_small(
    azure_selected: AzureBackupStore,
    container: _FakeContainer,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    container.put_complete("lodge-a.dump", b"PGDMP", container.clock)
    monkeypatch.setattr(store_module.shutil, "disk_usage", lambda path: _DiskUsage(100, 90, 10))

    assert backup_fetch.main(["lodge-a.dump", "--output", str(tmp_path / "a.dump")]) == 2
    assert not (tmp_path / "a.dump").exists()
