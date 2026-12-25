"""Capacity and crash-recovery guard for join-target scratch stores."""

from __future__ import annotations

import fcntl
import shutil
import tempfile
import threading
from collections.abc import Callable
from contextlib import contextmanager
from pathlib import Path
from time import monotonic
from typing import Any, Iterator, TypeVar

from backend.modules.ontology.tabular_mapping.common import MappingValidationError
from backend.modules.ontology.tabular_mapping.materialization.metrics import (
    SCRATCH_ORPHAN_CLEANUP_CALLS,
    SCRATCH_ORPHAN_CLEANUP_DIRECTORIES,
)

# Versioned so a rolling deploy never mistakes an older worker's unlocked
# scratch directory for an orphan.
SCRATCH_PREFIX = "lodge-join-targets-v2-"
SCRATCH_ROOT = Path(tempfile.gettempdir())
MAX_SCRATCH_BYTES = 16 * 1024**3
STORE_RESERVATION_BYTES = 4 * 1024**3
GLOBAL_MAX_SCRATCH_BYTES = MAX_SCRATCH_BYTES
MIN_FREE_BYTES = 1024**3
_CAPACITY_POLL_SECONDS = 0.05
_CANCEL_POLL_SECONDS = 5.0
_ROOT_LOCK_NAME = ".lodge-join-targets.lock"
_RESERVATION_FILE = ".reservation-bytes"
_T = TypeVar("_T")


def _directory_bytes(path: Path) -> int:
    total = 0
    try:
        items = path.rglob("*")
        for item in items:
            try:
                if item.is_file():
                    total += item.stat().st_size
            except FileNotFoundError:
                # DuckDB atomically replaces and removes spill fragments.
                continue
    except FileNotFoundError:
        return 0
    return total


@contextmanager
def _root_lock() -> Iterator[None]:
    SCRATCH_ROOT.mkdir(parents=True, exist_ok=True)
    with (SCRATCH_ROOT / _ROOT_LOCK_NAME).open("a+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def _cleanup_orphans_locked() -> int:
    removed = 0
    for path in SCRATCH_ROOT.glob(f"{SCRATCH_PREFIX}*"):
        if not path.is_dir():
            continue
        lock_path = path / ".owner.lock"
        try:
            with lock_path.open("a+b") as lock:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    continue
                shutil.rmtree(path)
                removed += 1
        except FileNotFoundError:
            continue
    return removed


def cleanup_orphaned_target_scratch() -> int:
    """Delete stores whose process lock was released by exit or SIGKILL."""

    with _root_lock():
        removed = _cleanup_orphans_locked()
    _record_orphan_cleanup(removed)
    return removed


def _record_orphan_cleanup(removed: int) -> None:
    SCRATCH_ORPHAN_CLEANUP_CALLS.inc()
    SCRATCH_ORPHAN_CLEANUP_DIRECTORIES.inc(removed)


def _reserved_bytes_locked() -> int:
    total = 0
    for path in SCRATCH_ROOT.glob(f"{SCRATCH_PREFIX}*"):
        try:
            total += int((path / _RESERVATION_FILE).read_text().strip())
        except (FileNotFoundError, ValueError):
            # A version-matched live store with missing metadata must not make
            # the allocator optimistic.
            total += STORE_RESERVATION_BYTES
    return total


def _global_bytes_locked() -> int:
    return sum(
        _directory_bytes(path) for path in SCRATCH_ROOT.glob(f"{SCRATCH_PREFIX}*") if path.is_dir()
    )


class JoinTargetScratch:
    """One locked scratch directory with a process-RSS-independent disk cap."""

    def __init__(self) -> None:
        self._temporary: tempfile.TemporaryDirectory[str] | None = None
        self._lock: Any = None
        with _root_lock():
            removed = _cleanup_orphans_locked()
            _record_orphan_cleanup(removed)
            reserved = _reserved_bytes_locked()
            if reserved + STORE_RESERVATION_BYTES > GLOBAL_MAX_SCRATCH_BYTES:
                raise MappingValidationError(
                    "relationship target scratch capacity is reserved by concurrent runs"
                )
            self._temporary = tempfile.TemporaryDirectory(
                prefix=SCRATCH_PREFIX,
                dir=SCRATCH_ROOT,
            )
            self.path = Path(self._temporary.name)
            self.name = str(self.path)
            self._lock = (self.path / ".owner.lock").open("a+b")
            fcntl.flock(self._lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            (self.path / _RESERVATION_FILE).write_text(str(STORE_RESERVATION_BYTES))
        try:
            self.check_capacity()
        except BaseException:
            self.cleanup()
            raise

    @property
    def bytes_used(self) -> int:
        return _directory_bytes(self.path)

    def check_capacity(self) -> None:
        used = self.bytes_used
        free = shutil.disk_usage(self.path).free
        if used > STORE_RESERVATION_BYTES:
            raise MappingValidationError(
                f"relationship target scratch exceeded its {STORE_RESERVATION_BYTES} byte reserve"
            )
        with _root_lock():
            global_used = _global_bytes_locked()
        if global_used > GLOBAL_MAX_SCRATCH_BYTES:
            raise MappingValidationError(
                f"relationship target scratch exceeded global {GLOBAL_MAX_SCRATCH_BYTES} byte cap"
            )
        if free < MIN_FREE_BYTES:
            raise MappingValidationError(
                "relationship target scratch stopped before exhausting worker disk: "
                f"{free} bytes free"
            )

    def execute_guarded(
        self,
        connection: Any,
        sql: str,
        parameters: Any = None,
        *,
        cancellation_probe: Callable[[], None] | None = None,
    ) -> Any:
        """Interrupt a growing DuckDB statement when total scratch breaches its cap."""

        return self.call_guarded(
            connection,
            lambda: (
                connection.execute(sql)
                if parameters is None
                else connection.execute(sql, parameters)
            ),
            cancellation_probe=cancellation_probe,
        )

    def call_guarded(
        self,
        connection: Any,
        operation: Callable[[], _T],
        *,
        cancellation_probe: Callable[[], None] | None = None,
    ) -> _T:
        """Guard execute and fetch operations against disk and cancellation."""

        stopped = threading.Event()
        violation: list[BaseException] = []

        def monitor() -> None:
            next_cancel_probe = monotonic() + _CANCEL_POLL_SECONDS
            while not stopped.wait(_CAPACITY_POLL_SECONDS):
                try:
                    self.check_capacity()
                    if cancellation_probe is not None and monotonic() >= next_cancel_probe:
                        cancellation_probe()
                        next_cancel_probe = monotonic() + _CANCEL_POLL_SECONDS
                except BaseException as exc:
                    violation.append(exc)
                    connection.interrupt()
                    return

        watcher = threading.Thread(target=monitor, name="join-scratch-cap", daemon=True)
        watcher.start()
        operation_error: BaseException | None
        try:
            result = operation()
        except BaseException as exc:
            operation_error = exc
        else:
            operation_error = None
        finally:
            stopped.set()
            watcher.join()
        if violation:
            if operation_error is not None:
                raise violation[0] from operation_error
            raise violation[0]
        if operation_error is not None:
            raise operation_error
        self.check_capacity()
        return result

    def cleanup(self) -> None:
        with _root_lock():
            if self._lock is not None:
                self._lock.close()
                self._lock = None
            if self._temporary is not None:
                self._temporary.cleanup()
                self._temporary = None


__all__ = [
    "JoinTargetScratch",
    "GLOBAL_MAX_SCRATCH_BYTES",
    "MAX_SCRATCH_BYTES",
    "MIN_FREE_BYTES",
    "SCRATCH_ROOT",
    "STORE_RESERVATION_BYTES",
    "cleanup_orphaned_target_scratch",
]
