"""The API stall watchdog names the blocking code once per stall."""

from __future__ import annotations

import asyncio
import logging
import os
import threading
import time

import pytest

from backend.core.observability.stall_watchdog import (
    WATCHDOG_THREAD_NAME,
    PoolState,
    StallWatchdog,
    running_stall_watchdog,
)
from backend.core.observability.thread_snapshot import Frame, ThreadSnapshot

pytestmark = pytest.mark.unit

LOGGER = "backend.core.observability.stall_watchdog"
IDLE = PoolState(borrowed=0, total=40, waiting=0)
EXHAUSTED = PoolState(borrowed=40, total=40, waiting=3)
LOOP_ID = 111


def _snapshots() -> list[ThreadSnapshot]:
    def thread(ident: int, name: str, function: str) -> ThreadSnapshot:
        frame = Frame(filename=f"/app/backend/{function}.py", lineno=7, function=function)
        return ThreadSnapshot(id=ident, name=name, daemon=False, frames=[frame], truncated=False)

    return [
        thread(5, "AnyIO worker thread", "wait_for_row_lock"),
        thread(LOOP_ID, "MainThread", "blocking_handler"),
        thread(9, WATCHDOG_THREAD_NAME, "check"),
    ]


def _watchdog(**kwargs) -> StallWatchdog:
    watchdog = StallWatchdog(now=0.0, snapshot=_snapshots, **kwargs)
    watchdog.record_heartbeat(0.0, loop_thread_id=LOOP_ID, pool=IDLE)
    return watchdog


def _warnings(caplog) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.name == LOGGER]


def test_a_blocked_loop_dumps_stacks_once_with_the_loop_thread_first(caplog):
    caplog.set_level(logging.WARNING, logger=LOGGER)
    watchdog = _watchdog()

    for now in (1.0, 4.9, 5.0, 6.0, 9.0):
        watchdog.check(now)

    [dump] = _warnings(caplog)
    assert dump.startswith(
        f"API event loop has not run for 5.0s (pid {os.getpid()}); thread stacks:"
    )
    loop_line = dump.index("--- MainThread (111) [event loop]")
    assert loop_line < dump.index("--- AnyIO worker thread (5)")
    assert "backend/blocking_handler.py:7 in blocking_handler" in dump
    assert "/app/" not in dump
    assert WATCHDOG_THREAD_NAME not in dump


def test_a_resumed_loop_reports_how_long_it_stalled(caplog):
    caplog.set_level(logging.WARNING, logger=LOGGER)
    watchdog = _watchdog()
    watchdog.check(6.0)

    watchdog.record_heartbeat(26.0, loop_thread_id=LOOP_ID, pool=IDLE)
    watchdog.check(26.5)

    assert _warnings(caplog)[-1] == "API event loop resumed after a 26.0s stall"


def test_an_exhausted_thread_pool_dumps_once_and_reports_recovery(caplog):
    caplog.set_level(logging.WARNING, logger=LOGGER)
    watchdog = _watchdog()

    for second in range(1, 8):
        watchdog.record_heartbeat(float(second), loop_thread_id=LOOP_ID, pool=EXHAUSTED)
        watchdog.check(float(second) + 0.1)
    watchdog.record_heartbeat(8.0, loop_thread_id=LOOP_ID, pool=IDLE)
    watchdog.check(8.1)

    dump, recovered = _warnings(caplog)
    assert dump.startswith(
        "API thread pool exhausted for 5.1s (40/40 threads busy, 3 waiting) "
        f"(pid {os.getpid()}); thread stacks:"
    )
    assert "wait_for_row_lock" in dump
    assert recovered == "API thread pool recovered after 7.1s exhausted"


def test_a_busy_pool_with_no_queued_request_is_not_a_stall(caplog):
    caplog.set_level(logging.WARNING, logger=LOGGER)
    watchdog = _watchdog()
    busy = PoolState(borrowed=40, total=40, waiting=0)

    for second in range(1, 12):
        watchdog.record_heartbeat(float(second), loop_thread_id=LOOP_ID, pool=busy)
        watchdog.check(float(second))

    assert _warnings(caplog) == []


def test_a_second_stall_inside_the_cooldown_logs_without_a_dump(caplog):
    caplog.set_level(logging.WARNING, logger=LOGGER)
    watchdog = _watchdog(dump_cooldown_seconds=60.0)
    watchdog.check(6.0)
    watchdog.record_heartbeat(10.0, loop_thread_id=LOOP_ID, pool=IDLE)
    watchdog.check(10.0)

    watchdog.check(16.0)

    messages = _warnings(caplog)
    assert len(messages) == 3
    assert messages[2] == (
        f"API event loop has not run for 6.0s (pid {os.getpid()}); "
        "stack dump skipped, the last one was 10s ago"
    )


def test_running_watchdog_catches_a_real_blocked_loop_and_stops_cleanly(caplog):
    caplog.set_level(logging.WARNING, logger=LOGGER)

    def block_the_loop_for_a_moment() -> None:
        time.sleep(0.6)

    async def scenario() -> None:
        watchdog = StallWatchdog(now=time.monotonic(), threshold_seconds=0.3)
        async with running_stall_watchdog(
            heartbeat_interval_seconds=0.05, check_interval_seconds=0.05, watchdog=watchdog
        ):
            await asyncio.sleep(0.15)
            block_the_loop_for_a_moment()
            await asyncio.sleep(0.2)

    asyncio.run(scenario())

    messages = _warnings(caplog)
    assert any(
        m.startswith("API event loop has not run") and "block_the_loop_for_a_moment" in m
        for m in messages
    )
    assert any(m.startswith("API event loop resumed after a") for m in messages)
    assert not any(t.name == WATCHDOG_THREAD_NAME for t in threading.enumerate())
