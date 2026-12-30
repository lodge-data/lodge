"""Shared process-memory admission for materialization row preparation."""

from __future__ import annotations

import os
import resource
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from backend.config import settings

_MIB = 1024 * 1024
_MIN_NATIVE_MEMORY_BYTES = 128 * _MIB


@dataclass(frozen=True)
class MaterializationResourceBudget:
    """Conservative incremental allowance for one concurrent worker job."""

    configured_worker_limit_bytes: int
    detected_cgroup_limit_bytes: int | None
    current_cgroup_usage_bytes: int | None
    worker_limit_bytes: int
    reserve_bytes: int
    concurrent_jobs: int
    current_rss_bytes: int
    per_job_limit_bytes: int
    process_headroom_bytes: int
    cgroup_file_bytes: int | None = None
    cgroup_inactive_file_bytes: int | None = None

    def diagnostics(self) -> dict[str, int]:
        """Numeric admission evidence; file cache remains charged conservatively."""
        values = {
            "configured_limit_bytes": self.configured_worker_limit_bytes,
            "cgroup_limit_bytes": self.detected_cgroup_limit_bytes,
            "cgroup_usage_bytes": self.current_cgroup_usage_bytes,
            "cgroup_file_bytes": self.cgroup_file_bytes,
            "cgroup_inactive_file_bytes": self.cgroup_inactive_file_bytes,
            "worker_limit_bytes": self.worker_limit_bytes,
            "reserve_bytes": self.reserve_bytes,
            "rss_bytes": self.current_rss_bytes,
            "charged_bytes": max(self.current_rss_bytes, self.current_cgroup_usage_bytes or 0),
            "headroom_bytes": self.process_headroom_bytes,
            "per_job_limit_bytes": self.per_job_limit_bytes,
            "admitted_bytes": self.admitted_incremental_bytes,
        }
        return {name: value for name, value in values.items() if value is not None}

    @property
    def admitted_incremental_bytes(self) -> int:
        return min(self.per_job_limit_bytes, self.process_headroom_bytes)

    def admits(self, incremental_bytes: int) -> bool:
        return 0 <= incremental_bytes <= self.admitted_incremental_bytes

    def native_memory_bytes(self, configured_bytes: int) -> int:
        """Grant DuckDB half of the admitted allowance, never below the floor.

        ``configured_bytes`` is a floor, not a ceiling: pinning DuckDB to the
        448 MiB default starved a 4 CPU / 8 GiB job that had ~3 GiB admitted and
        unused, and a wide time-series run died with "could not
        allocate block" while preparing rows.

        The split is even because both halves are real consumers: DuckDB holds
        the reduction buffers, and the Python/Arrow side that drains DuckDB's
        output needs comparable room. Peak process RSS on the comparable Games
        run was ~1.27 GiB, of which the Python side accounted for well under
        1 GiB, so half of a ~3 GiB admission covers it with margin.
        """

        admitted = self.admitted_incremental_bytes
        granted = min(max(admitted // 2, configured_bytes), admitted)
        if granted < _MIN_NATIVE_MEMORY_BYTES:
            raise MaterializationMemoryCapacityError(
                "materialization worker has less than 128 MiB of safe native memory headroom"
            )
        return granted


def is_worker_memory_busy(error: BaseException) -> bool:
    """Whether a run was refused only because other work holds the worker's memory.

    The run's own allowance is big enough, so it fits once that work finishes.
    A worker too small for any run is a real capacity failure, not a wait, and so
    is one that runs a single job: nothing else there will give memory back.
    """

    current: BaseException | None = error
    while current is not None:
        diagnostics = getattr(current, "diagnostics", None) or {}
        headroom = diagnostics.get("headroom_bytes")
        per_job = diagnostics.get("per_job_limit_bytes")
        if headroom is not None and per_job is not None:
            whole_worker = diagnostics["worker_limit_bytes"] - diagnostics["reserve_bytes"]
            return headroom < _MIN_NATIVE_MEMORY_BYTES <= per_job < whole_worker
        current = current.__cause__
    return False


class MaterializationMemoryCapacityError(RuntimeError):
    """The configured worker ceiling cannot safely admit another reduction."""


def current_process_rss_bytes() -> int:
    """Return current RSS on Linux and a conservative peak fallback elsewhere."""

    try:
        resident_pages = int(Path("/proc/self/statm").read_text(encoding="ascii").split()[1])
    except (FileNotFoundError, IndexError, OSError, ValueError):
        value = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return int(value if sys.platform == "darwin" else value * 1024)
    return resident_pages * int(os.sysconf("SC_PAGE_SIZE"))


def materialization_resource_budget(
    *,
    config: Any = settings,
    current_rss_bytes: int | None = None,
    cgroup_limit_bytes: int | None = None,
    cgroup_usage_bytes: int | None = None,
    detect_cgroup_limit: bool = True,
) -> MaterializationResourceBudget:
    configured_limit = int(config.materialization_worker_memory_mib) * _MIB
    detected_limit = cgroup_limit_bytes
    if detected_limit is None and detect_cgroup_limit:
        detected_limit = current_cgroup_memory_limit_bytes()
    detected_usage = cgroup_usage_bytes
    if detected_usage is None and detect_cgroup_limit:
        detected_usage = current_cgroup_memory_usage_bytes()
    worker_limit = (
        min(configured_limit, detected_limit)
        if isinstance(detected_limit, int)
        else configured_limit
    )
    reserve = int(config.materialization_worker_memory_reserve_mib) * _MIB
    concurrent_jobs = int(config.worker_processes) * int(config.worker_threads)
    per_job = max(0, worker_limit - reserve) // concurrent_jobs
    current_rss = current_process_rss_bytes() if current_rss_bytes is None else current_rss_bytes
    charged_current = max(current_rss, detected_usage or 0)
    file_stats = current_cgroup_file_bytes() if detect_cgroup_limit else {}
    return MaterializationResourceBudget(
        configured_worker_limit_bytes=configured_limit,
        detected_cgroup_limit_bytes=detected_limit,
        current_cgroup_usage_bytes=detected_usage,
        worker_limit_bytes=worker_limit,
        reserve_bytes=reserve,
        concurrent_jobs=concurrent_jobs,
        current_rss_bytes=current_rss,
        per_job_limit_bytes=per_job,
        process_headroom_bytes=max(0, worker_limit - reserve - charged_current),
        cgroup_file_bytes=file_stats.get("file"),
        cgroup_inactive_file_bytes=file_stats.get("inactive_file"),
    )


def current_cgroup_file_bytes() -> dict[str, int]:
    """Read cache diagnostics, without assuming dirty or inactive pages are free."""
    for path, names in (
        (Path("/sys/fs/cgroup/memory.stat"), ("file", "inactive_file")),
        (Path("/sys/fs/cgroup/memory/memory.stat"), ("total_cache", "total_inactive_file")),
    ):
        try:
            fields = dict(line.split() for line in path.read_text(encoding="ascii").splitlines())
            return {
                label: int(fields[name])
                for label, name in zip(("file", "inactive_file"), names)
                if name in fields and int(fields[name]) >= 0
            }
        except (OSError, ValueError):
            continue
    return {}


def current_cgroup_memory_limit_bytes() -> int | None:
    """Return the Linux container ceiling, or None outside a bounded cgroup."""

    for path in (
        Path("/sys/fs/cgroup/memory.max"),
        Path("/sys/fs/cgroup/memory/memory.limit_in_bytes"),
    ):
        try:
            raw = path.read_text(encoding="ascii").strip()
            value = int(raw)
        except (FileNotFoundError, OSError, ValueError):
            continue
        # v1 represents "unlimited" with a huge page-aligned integer.
        if value < 1 << 60:
            return value
    return None


def current_cgroup_memory_usage_bytes() -> int | None:
    """Return the live container charge, including sibling worker processes."""

    for path in (
        Path("/sys/fs/cgroup/memory.current"),
        Path("/sys/fs/cgroup/memory/memory.usage_in_bytes"),
    ):
        try:
            value = int(path.read_text(encoding="ascii").strip())
        except (FileNotFoundError, OSError, ValueError):
            continue
        if value >= 0:
            return value
    return None


def configured_native_memory_bytes(*, config: Any = settings) -> int:
    return int(config.materialization_native_memory_mib) * _MIB


__all__ = [
    "MaterializationMemoryCapacityError",
    "MaterializationResourceBudget",
    "configured_native_memory_bytes",
    "current_cgroup_memory_limit_bytes",
    "current_cgroup_memory_usage_bytes",
    "current_process_rss_bytes",
    "is_worker_memory_busy",
    "materialization_resource_budget",
]
