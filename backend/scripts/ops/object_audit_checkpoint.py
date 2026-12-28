"""Private, version-aware checkpoints for a privileged scan campaign."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import sqlite3
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from backend.modules.object_storage.azure import AzureBlobBackend
from backend.modules.object_storage.base import ObjectStorageBackend
from backend.modules.object_storage.encrypted import EncryptingBackend
from backend.modules.object_storage.quota import StorageQuotaBackend


def physical_storage(storage: ObjectStorageBackend) -> ObjectStorageBackend:
    raw = storage.inner if isinstance(storage, EncryptingBackend) else storage
    return raw._inner if isinstance(raw, StorageQuotaBackend) else raw


def azure_version(etag: Any) -> str | None:
    # Azure listing returns unquoted ETags; blob HEAD returns HTTP quoted ETags.
    if not etag:
        return None
    value = str(etag)
    return value[1:-1] if value.startswith('"') and value.endswith('"') else value


def versions(storage: ObjectStorageBackend) -> Iterator[tuple[str, str | None]]:
    """Azure listing ETags allow reuse; other backends always rescan.

    This root-only operator adapter intentionally inspects the physical provider
    client. It does not alter the tenant-scoped product storage interface.
    """
    raw = physical_storage(storage)
    if isinstance(raw, AzureBlobBackend):
        for blob in raw._container.list_blobs():
            if blob.name != "_health_probe":
                yield blob.name, azure_version(blob.etag)
    else:
        for key in storage.list():
            yield key, None


def current_version(storage: ObjectStorageBackend, key: str) -> str | None:
    raw = physical_storage(storage)
    if isinstance(raw, AzureBlobBackend):
        return azure_version(raw._container.get_blob_client(key).get_blob_properties().etag)
    return None


def private_path(path: Path) -> None:
    if path.is_symlink():
        raise PermissionError("Audit checkpoint must not be a symlink.")
    if path.exists() and (path.stat().st_uid != os.geteuid() or path.stat().st_mode & 0o077):
        raise PermissionError("Audit checkpoint must be private and operator-owned.")


class Checkpoint:
    def __init__(self, directory: Path):
        path = directory / "checkpoint.sqlite3"
        for candidate in (path, Path(str(path) + "-journal")):
            private_path(candidate)
        self.db = sqlite3.connect(path)
        path.chmod(0o600)
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS objects "
            "(key_hash TEXT PRIMARY KEY, version TEXT NOT NULL, result TEXT NOT NULL)"
        )
        self.db.commit()

    def get(self, key: str, version: str | None) -> dict[str, Any] | None:
        if not version:
            return None
        row = self.db.execute(
            "SELECT result FROM objects WHERE key_hash=? AND version=?",
            (hashlib.sha256(key.encode()).hexdigest(), version),
        ).fetchone()
        return json.loads(row[0]) if row else None

    def save(self, key: str, version: str | None, result: dict[str, Any]) -> None:
        if not version or result["status"] != "clean":
            return
        self.db.execute(
            "INSERT INTO objects VALUES(?,?,?) ON CONFLICT(key_hash) DO UPDATE "
            "SET version=excluded.version,result=excluded.result",
            (hashlib.sha256(key.encode()).hexdigest(), version, json.dumps(result)),
        )
        self.db.commit()

    def close(self) -> None:
        self.db.close()


def prune_superseded(root: Path, current: str) -> None:
    """Drop bulky working files that no later campaign can read.

    Verdicts are never reused across campaigns, so an old checkpoint is dead
    weight. Every summary stays, as does the journal that completed a campaign
    and every journal of a campaign with a scanner refusal. The caller holds the
    campaign lock. Audits run without a campaign keep no such files.
    """
    for directory in root.iterdir():
        try:
            if directory.is_symlink() or not directory.is_dir() or directory.name == current:
                continue
            if str(uuid.UUID(directory.name)) != directory.name:
                continue
            for name in ("checkpoint.sqlite3", "checkpoint.sqlite3-journal"):
                (directory / name).unlink(missing_ok=True)
            summary = json.loads((directory / "summary.json").read_text())
            runs = directory / "runs"
            if summary["verdicts"].get("scanner-refused") or runs.is_symlink():
                continue
            for run in runs.iterdir() if runs.is_dir() else ():
                if run.is_symlink():
                    continue
                status = json.loads((run / "summary.json").read_text())["status"]
                if not status.startswith("completed-"):
                    (run / "objects.jsonl").unlink(missing_ok=True)
        except (OSError, ValueError, KeyError):
            # Unreadable reports stay for an operator; cleanup never stops a scan.
            continue


@contextmanager
def campaign(
    root: Path, context: str | None, continue_only: bool
) -> Iterator[tuple[Path, Path, Checkpoint | None] | None]:
    """Keep a single resumable campaign; a new weekly run starts after completion."""
    checkpoint = None
    lock = None
    try:
        if context:
            if len(context) != 64 or any(c not in "0123456789abcdef" for c in context):
                raise ValueError("Audit resume context must be a SHA256 digest.")
            path = root / "campaign.lock"
            private_path(path)
            lock = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            marker = root / "current.json"
            private_path(marker)
            current = json.loads(marker.read_text()) if marker.exists() else None
            directory = None
            pending = False
            if current:
                old = root / str(uuid.UUID(current["id"]))
                private_path(old)
                old_summary = old / "summary.json"
                private_path(old_summary)
                pending = not old_summary.exists() or not json.loads(old_summary.read_text())[
                    "status"
                ].startswith("completed-")
            if current and pending and current["context"] == context:
                directory = old
            if directory is None:
                if continue_only and not pending:
                    yield None
                    return
                directory = root / str(uuid.uuid4())
                directory.mkdir(mode=0o700)
                temp = root / "current.tmp"
                private_path(temp)
                fd = os.open(temp, os.O_CREAT | os.O_WRONLY | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
                with os.fdopen(fd, "w") as stream:
                    json.dump({"id": directory.name, "context": context}, stream)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temp, marker)
                directory_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    os.fsync(directory_fd)
                finally:
                    os.close(directory_fd)
                prune_superseded(root, directory.name)
            checkpoint = Checkpoint(directory)
            runs = directory / "runs"
            private_path(runs)
            runs.mkdir(mode=0o700, exist_ok=True)
            run = runs / str(uuid.uuid4())
            run.mkdir(mode=0o700)
            yield directory, run, checkpoint
        elif continue_only:
            raise ValueError("Continuation requires a resume context.")
        else:
            directory = root / str(uuid.uuid4())
            directory.mkdir(mode=0o700)
            yield directory, directory, None
    finally:
        if checkpoint:
            checkpoint.close()
        if lock is not None:
            os.close(lock)
