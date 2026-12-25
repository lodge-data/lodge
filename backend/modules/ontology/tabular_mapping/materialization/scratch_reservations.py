"""Cross-process reservations for native materialization scratch space."""

from __future__ import annotations

import fcntl
import json
import os
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psutil

_REGISTRY = ".lodge-native-scratch-reservations.json"


@dataclass(frozen=True)
class ScratchReservation:
    parent: Path
    token: str
    limit_bytes: int

    def release(self) -> None:
        _update_registry(self.parent, remove=self.token)


def reserve_scratch(
    parent: Path,
    *,
    scratch: Path,
    desired_bytes: int,
    minimum_bytes: int,
    free_reserve_bytes: int,
) -> ScratchReservation:
    """Atomically reserve bytes not already charged to another live store."""

    token = uuid.uuid4().hex
    pid = os.getpid()
    started = psutil.Process(pid).create_time()

    def _reserve(records: dict[str, dict[str, Any]]) -> int:
        unconsumed = sum(
            max(0, int(record["limit_bytes"]) - _directory_bytes(Path(record["path"])))
            for record in records.values()
        )
        available = max(
            0,
            shutil.disk_usage(parent).free - free_reserve_bytes - unconsumed,
        )
        admitted = min(desired_bytes, available)
        if admitted < minimum_bytes:
            raise ScratchReservationCapacityError(
                "native materialization cannot reserve its minimum scratch capacity"
            )
        records[token] = {
            "pid": pid,
            "process_started": started,
            "path": str(scratch),
            "limit_bytes": admitted,
        }
        return admitted

    admitted = _update_registry(parent, mutate=_reserve)
    return ScratchReservation(parent=parent, token=token, limit_bytes=admitted)


def _update_registry(
    parent: Path,
    *,
    mutate: Any | None = None,
    remove: str | None = None,
) -> Any:
    registry = parent / _REGISTRY
    with registry.open("a+", encoding="utf-8") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            handle.seek(0)
            try:
                loaded = json.load(handle)
            except (json.JSONDecodeError, ValueError):
                loaded = {}
            records = {
                str(token): record
                for token, record in loaded.items()
                if isinstance(record, dict) and _record_is_live(record)
            }
            if remove is not None:
                records.pop(remove, None)
            result = mutate(records) if mutate is not None else None
            handle.seek(0)
            handle.truncate()
            json.dump(records, handle, separators=(",", ":"), sort_keys=True)
            handle.flush()
            os.fsync(handle.fileno())
            return result
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _record_is_live(record: dict[str, Any]) -> bool:
    try:
        pid = int(record["pid"])
        expected_start = float(record["process_started"])
        path = Path(str(record["path"]))
        limit = int(record["limit_bytes"])
        process = psutil.Process(pid)
        return (
            limit > 0
            and path.is_dir()
            and abs(process.create_time() - expected_start) < 0.001
            and process.is_running()
            and process.status() != psutil.STATUS_ZOMBIE
        )
    except (KeyError, OSError, TypeError, ValueError, psutil.Error):
        return False


def _directory_bytes(root: Path) -> int:
    total = 0
    for directory, _subdirectories, filenames in os.walk(root):
        for filename in filenames:
            try:
                total += (Path(directory) / filename).stat().st_size
            except FileNotFoundError:
                continue
    return total


class ScratchReservationCapacityError(RuntimeError):
    """The shared scratch pool cannot safely admit another native store."""


__all__ = [
    "ScratchReservation",
    "ScratchReservationCapacityError",
    "reserve_scratch",
]
