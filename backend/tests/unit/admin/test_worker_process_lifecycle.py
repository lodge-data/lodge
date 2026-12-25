from __future__ import annotations

import logging
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

from backend.modules.ontology.tabular_mapping.materialization import target_scratch
from backend.modules.ontology.tabular_mapping.materialization.metrics import (
    SCRATCH_ORPHAN_CLEANUP_CALLS,
    SCRATCH_ORPHAN_CLEANUP_DIRECTORIES,
    SCRATCH_ORPHAN_CLEANUP_FAILURES,
)
from backend.modules.ontology.tabular_mapping.materialization.target_scratch import (
    JoinTargetScratch,
)
from backend.workers import process_lifecycle
from backend.workers.process_lifecycle import (
    WORKER_STATUS_FD_ENV,
    WorkerProcessLifecycleMiddleware,
)


def test_worker_process_boot_reports_its_pid_once(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    read_fd, write_fd = os.pipe()
    monkeypatch.setenv(WORKER_STATUS_FD_ENV, str(write_fd))
    calls_before = SCRATCH_ORPHAN_CLEANUP_CALLS._value.get()

    WorkerProcessLifecycleMiddleware().after_process_boot(object())  # type: ignore[arg-type]

    assert os.read(read_fd, 128) == f"{os.getpid()}\n".encode()
    assert SCRATCH_ORPHAN_CLEANUP_CALLS._value.get() == calls_before + 1
    assert WORKER_STATUS_FD_ENV not in os.environ
    os.close(read_fd)


def test_worker_process_boot_reaps_orphans_but_preserves_live_store(
    monkeypatch,
    tmp_path: Path,
) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setattr(target_scratch, "SCRATCH_ROOT", tmp_path)
    monkeypatch.setattr(target_scratch, "MIN_FREE_BYTES", 0)
    live = JoinTargetScratch()
    orphan = tmp_path / f"{target_scratch.SCRATCH_PREFIX}orphan"
    orphan.mkdir()
    (orphan / ".owner.lock").touch()
    read_fd, write_fd = os.pipe()
    monkeypatch.setenv(WORKER_STATUS_FD_ENV, str(write_fd))
    calls_before = SCRATCH_ORPHAN_CLEANUP_CALLS._value.get()
    directories_before = SCRATCH_ORPHAN_CLEANUP_DIRECTORIES._value.get()
    try:
        WorkerProcessLifecycleMiddleware().after_process_boot(object())  # type: ignore[arg-type]
        assert not orphan.exists()
        assert live.path.exists()
        assert os.read(read_fd, 128) == f"{os.getpid()}\n".encode()
        assert SCRATCH_ORPHAN_CLEANUP_CALLS._value.get() == calls_before + 1
        assert SCRATCH_ORPHAN_CLEANUP_DIRECTORIES._value.get() == directories_before + 1
    finally:
        live.cleanup()
        os.close(read_fd)


def test_worker_process_boot_reports_pid_when_scratch_cleanup_fails(
    monkeypatch,
    caplog,
) -> None:  # type: ignore[no-untyped-def]
    def fail_cleanup() -> int:
        raise OSError("scratch root unavailable")

    monkeypatch.setattr(target_scratch, "cleanup_orphaned_target_scratch", fail_cleanup)
    read_fd, write_fd = os.pipe()
    monkeypatch.setenv(WORKER_STATUS_FD_ENV, str(write_fd))
    failures_before = SCRATCH_ORPHAN_CLEANUP_FAILURES._value.get()
    try:
        with caplog.at_level(logging.WARNING, logger="backend.workers.process_lifecycle"):
            WorkerProcessLifecycleMiddleware().after_process_boot(object())  # type: ignore[arg-type]
        assert os.read(read_fd, 128) == f"{os.getpid()}\n".encode()
        assert SCRATCH_ORPHAN_CLEANUP_FAILURES._value.get() == failures_before + 1
        assert "Worker-local join-target scratch cleanup failed" in caplog.text
    finally:
        os.close(read_fd)


def _message(actor: str, message_id: str) -> SimpleNamespace:
    return SimpleNamespace(actor_name=actor, message_id=message_id)


def test_every_finished_message_returns_freed_memory(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    calls: list[str] = []
    monkeypatch.setattr(process_lifecycle, "release_native_memory", lambda: calls.append("release"))
    middleware = WorkerProcessLifecycleMiddleware()
    message = _message("process_connector_sync", "m-1")

    middleware.before_process_message(object(), message)  # type: ignore[arg-type]
    middleware.after_process_message(object(), message, result=None)  # type: ignore[arg-type]
    middleware.before_process_message(object(), message)  # type: ignore[arg-type]
    middleware.after_process_message(object(), message, exception=RuntimeError("boom"))  # type: ignore[arg-type]

    assert calls == ["release", "release"]


def _fake_memory(monkeypatch, rss: list[int], peak: list[int]) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setattr(process_lifecycle, "release_native_memory", lambda: None)
    monkeypatch.setattr(process_lifecycle, "_rss_bytes", lambda: rss.pop(0))
    monkeypatch.setattr(process_lifecycle, "_peak_rss_bytes", lambda: peak.pop(0))


def test_a_message_that_grows_the_process_is_reported_with_what_ran_beside_it(
    monkeypatch, caplog
) -> None:  # type: ignore[no-untyped-def]
    mib = 1024 * 1024
    # sync: 600 -> 900 MiB (peak 1400); the advance beside it grows nothing.
    _fake_memory(
        monkeypatch,
        rss=[600 * mib, 600 * mib, 900 * mib, 601 * mib],
        peak=[700 * mib, 700 * mib, 1400 * mib, 1400 * mib],
    )
    middleware = WorkerProcessLifecycleMiddleware()
    sync, advance = (
        _message("run_tabular_materialization_actor", "s-1"),
        _message("advance_managed_pipeline_run", "a-1"),
    )
    caplog.set_level(logging.INFO, logger=process_lifecycle.__name__)

    # Dramatiq runs each message on its own worker thread.
    with (
        ThreadPoolExecutor(max_workers=1) as sync_thread,
        ThreadPoolExecutor(max_workers=1) as advance_thread,
    ):
        sync_thread.submit(middleware.before_process_message, object(), sync).result()
        advance_thread.submit(middleware.before_process_message, object(), advance).result()
        sync_thread.submit(middleware.after_process_message, object(), sync, result=None).result()
        advance_thread.submit(
            middleware.after_process_message, object(), advance, result=None
        ).result()

    # The peak is charged to the sync alone; the advance overlapped it but
    # grew nothing, and the sync is still named beside the advance.
    reports = [r.getMessage() for r in caplog.records if "Worker RSS grew" in r.getMessage()]
    assert reports == [
        "Worker RSS grew during run_tabular_materialization_actor(s-1): 600 -> 900 MiB after "
        "release, peak 1400 MiB (+700 MiB); running beside it: advance_managed_pipeline_run"
    ]


def test_a_skipped_message_is_not_counted_as_running(monkeypatch, caplog) -> None:  # type: ignore[no-untyped-def]
    mib = 1024 * 1024
    _fake_memory(monkeypatch, rss=[600 * mib, 600 * mib, 700 * mib], peak=[0, 0, 0])
    middleware = WorkerProcessLifecycleMiddleware()
    deferred, sync = _message("deliver_event", "d-1"), _message("process_connector_sync", "s-1")
    caplog.set_level(logging.INFO, logger=process_lifecycle.__name__)

    middleware.before_process_message(object(), deferred)  # type: ignore[arg-type]
    middleware.after_skip_message(object(), deferred)  # type: ignore[arg-type]
    middleware.before_process_message(object(), sync)  # type: ignore[arg-type]
    middleware.after_process_message(object(), sync, result=None)  # type: ignore[arg-type]

    assert any("running beside it: nothing" in r.getMessage() for r in caplog.records)
