"""Report the real Dramatiq worker-process lifecycle to the container supervisor."""

from __future__ import annotations

import logging
import os
import threading

import dramatiq
import psutil

from backend.core.ops.native_memory import release_native_memory
from backend.modules.ontology.tabular_mapping.materialization.metrics import (
    SCRATCH_ORPHAN_CLEANUP_FAILURES,
)
from backend.worker_supervisor import WORKER_STATUS_FD_ENV

logger = logging.getLogger(__name__)
_MIB = 1024 * 1024
#: A message whose process RSS (after returning freed pages) or peak RSS grew
#: by at least this much is logged, naming every message running beside it.
RSS_GROWTH_REPORT_BYTES = 32 * _MIB
_PROCESS = psutil.Process()


def _rss_bytes() -> int:
    return int(_PROCESS.memory_info().rss)


def _peak_rss_bytes() -> int | None:
    """The process's RSS high-water mark (Linux ``VmHWM``); None where unavailable."""

    try:
        with open("/proc/self/status", encoding="ascii") as status:
            for line in status:
                if line.startswith("VmHWM:"):
                    return int(line.split()[1]) * 1024
    except OSError:
        return None
    return None


class WorkerProcessLifecycleMiddleware(dramatiq.Middleware):
    """Identify each booted WorkerProcess, return memory between messages, and
    report the messages that grow it."""

    def __init__(self) -> None:
        self._local = threading.local()
        self._running: dict[str, str] = {}
        self._running_lock = threading.Lock()
        # The high-water mark already charged to a message, so one peak is
        # reported once even when several messages overlapped it.
        self._charged_peak = 0

    def before_process_message(self, broker: dramatiq.Broker, message: dramatiq.Message) -> None:
        self._local.rss = _rss_bytes()
        self._local.peak = _peak_rss_bytes()
        with self._running_lock:
            self._local.beside = set(self._running.values())
            self._running[message.message_id] = message.actor_name

    def after_process_message(
        self,
        broker: dramatiq.Broker,
        message: dramatiq.Message,
        *,
        result: object = None,
        exception: BaseException | None = None,
    ) -> None:
        # Sibling processes share one container charge, so every process must
        # give back what its finished jobs freed, not only the one admitting.
        release_native_memory()
        self._report(message)

    def after_skip_message(self, broker: dramatiq.Broker, message: dramatiq.Message) -> None:
        # A skipped message never ran; its baseline must not become the next one's.
        self._local.rss = None
        self._local.beside = set()
        with self._running_lock:
            self._running.pop(message.message_id, None)

    def _report(self, message: dramatiq.Message) -> None:
        before = getattr(self._local, "rss", None)
        self._local.rss = None
        after = _rss_bytes()
        peak_before, peak_after = getattr(self._local, "peak", None), _peak_rss_bytes()
        with self._running_lock:
            self._running.pop(message.message_id, None)
            beside = sorted(set(self._running.values()) | getattr(self._local, "beside", set()))
            peak_growth = 0
            if peak_before is not None and peak_after is not None:
                peak_growth = peak_after - max(peak_before, self._charged_peak)
                self._charged_peak = max(self._charged_peak, peak_after)
        if before is None:
            return
        if after - before < RSS_GROWTH_REPORT_BYTES and peak_growth < RSS_GROWTH_REPORT_BYTES:
            return
        logger.info(
            "Worker RSS grew during %s(%s): %d -> %d MiB after release, peak %s MiB "
            "(+%d MiB); running beside it: %s",
            message.actor_name,
            message.message_id,
            before // _MIB,
            after // _MIB,
            peak_after // _MIB if peak_after is not None else "unknown",
            max(peak_growth, 0) // _MIB,
            ", ".join(beside) or "nothing",
        )

    def after_process_boot(self, broker: dramatiq.Broker) -> None:
        from backend.workers.access_context import mark_worker_process

        mark_worker_process()
        raw_fd = os.environ.pop(WORKER_STATUS_FD_ENV, None)
        if raw_fd is not None:
            status_fd = int(raw_fd)
            try:
                os.write(status_fd, f"{os.getpid()}\n".encode())
            finally:
                os.close(status_fd)
        try:
            from backend.modules.ontology.tabular_mapping.materialization.target_scratch import (
                cleanup_orphaned_target_scratch,
            )

            removed = cleanup_orphaned_target_scratch()
            if removed:
                logger.info("Reaped %d worker-local join-target scratch store(s)", removed)
        except Exception:  # noqa: BLE001 - scratch cleanup must not block worker boot
            SCRATCH_ORPHAN_CLEANUP_FAILURES.inc()
            logger.warning("Worker-local join-target scratch cleanup failed", exc_info=True)
