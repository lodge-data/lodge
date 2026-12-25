"""The run dispatch sweep runs apart from the scheduler tick.

While recovery was a task inside that tick, a long ``asset_graph_sensors_2m``
held the tick and no materialization was offered.
"""

from __future__ import annotations

import threading
import time
from contextlib import nullcontext

import pytest
from sqlalchemy import text
from sqlmodel import Session

import backend.workers.run_dispatch_loop as loop

pytestmark = pytest.mark.integration


def test_a_pass_commits_and_records_success(engine) -> None:
    seen: list[str] = []

    def sweep(session: Session) -> int:
        seen.append(session.execute(text("SHOW statement_timeout")).scalar_one())
        return 0

    before = loop.LAST_SUCCESS._value.get()
    assert loop.run_pass(engine, sweep) is True
    assert seen == ["1min"]
    assert loop.LAST_SUCCESS._value.get() >= before


def test_a_failed_pass_never_raises_and_records_nothing(engine) -> None:
    loop.LAST_SUCCESS.set(0)

    def sweep(_session: Session) -> int:
        raise RuntimeError("database went away")

    assert loop.run_pass(engine, sweep) is False
    assert loop.LAST_SUCCESS._value.get() == 0


def test_the_loop_keeps_sweeping_while_another_thread_is_wedged(
    monkeypatch: pytest.MonkeyPatch, engine
) -> None:
    # A tick task that never returns, like the 31-minute projection rebuild.
    wedged = threading.Event()
    release = threading.Event()

    def stuck_tick() -> None:
        wedged.set()
        release.wait(timeout=30)

    passes: list[float] = []

    def sweep(_session: Session) -> int:
        passes.append(time.monotonic())
        return 0

    monkeypatch.setattr(
        "backend.workers.system_database.create_system_engine", lambda **_kwargs: engine
    )
    monkeypatch.setattr(engine, "dispose", lambda: None)
    # The real scope needs a booted worker process; the thread wiring is
    # what is under test.
    monkeypatch.setattr(loop, "scheduler_access_scope", nullcontext)
    tick = threading.Thread(target=stuck_tick, daemon=True)
    tick.start()
    assert wedged.wait(timeout=5)
    stop = loop.start_run_dispatch_loop(sweep, interval_seconds=0.05)
    try:
        deadline = time.monotonic() + 5
        while len(passes) < 3 and time.monotonic() < deadline:
            time.sleep(0.02)
    finally:
        stop()
        release.set()
    assert len(passes) >= 3
