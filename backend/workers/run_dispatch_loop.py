"""The run-lifecycle sweep on its own thread, connection and cadence.

The sweep is what offers queued durable runs to their workers: a new run
whose first offer was lost, a run refused for admission or a fair turn, a run
backing off from contention, a run whose worker died. It used to be one
periodic task inside the scheduler's single tick, behind every other task.
One slow task therefore stopped all dispatch: while
``asset_graph_sensors_2m`` rebuilt a large network graph projection inline,
no materialization was offered, and a deploy that landed meanwhile could only
wait on the task's drain lease.

Here the sweep runs every ``INTERVAL`` on its own pooled connection, so no
tick task can delay or starve it. It needs no drain lease: each pass is a few
bounded statements (recovery sets its own statement and lock timeouts), and
an interrupted pass is simply repeated by the next process. Two schedulers
overlapping during a restart are safe for the same reason the sweep was safe
before: candidates are locked SKIP LOCKED and every offer is reserved first.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable

from prometheus_client import Gauge
from sqlalchemy import Engine
from sqlmodel import Session

from backend.workers.access_context import scheduler_access_scope

logger = logging.getLogger("lodge.scheduler.run_dispatch")

#: Short enough that a run whose contention backoff ended, or whose offer was
#: lost, is offered within seconds rather than at the next minute.
INTERVAL_SECONDS = 10.0
#: Bounds any statement the sweep issues without its own SET LOCAL.
STATEMENT_TIMEOUT = "60s"
_STOP_TIMEOUT_SECONDS = 70.0

LAST_SUCCESS = Gauge(
    "lodge_run_dispatch_last_success_timestamp_seconds",
    "Unix time the scheduler's run-lifecycle sweep last completed a pass.",
)


def start_run_dispatch_loop(
    sweep: Callable[[Session], int],
    *,
    interval_seconds: float = INTERVAL_SECONDS,
) -> Callable[[], None]:
    """Start the sweep thread; return a function that stops and joins it."""

    stop = threading.Event()
    thread = threading.Thread(
        target=_run, args=(sweep, stop, interval_seconds), name="run-dispatch", daemon=True
    )
    thread.start()

    def close() -> None:
        stop.set()
        thread.join(timeout=_STOP_TIMEOUT_SECONDS)
        if thread.is_alive():
            logger.warning("run dispatch loop did not stop within %.0fs", _STOP_TIMEOUT_SECONDS)

    return close


def _run(sweep: Callable[[Session], int], stop: threading.Event, interval: float) -> None:
    # Access scope lives in a context variable, which a new thread does not
    # inherit; the scheduler process is already marked as a worker.
    with scheduler_access_scope():
        from backend.workers.system_database import create_system_engine

        # Its own single connection: a tick task holding the scheduler's pool
        # cannot make the sweep wait for one.
        engine = create_system_engine(pool_size=1, max_overflow=0)
        try:
            while not stop.is_set():
                started = time.monotonic()
                run_pass(engine, sweep)
                stop.wait(max(0.0, interval - (time.monotonic() - started)))
        finally:
            engine.dispose()


def run_pass(engine: Engine, sweep: Callable[[Session], int]) -> bool:
    """Run one sweep pass; return whether it completed. Never raises."""

    try:
        with Session(engine) as session:
            session.connection().exec_driver_sql(f"SET statement_timeout = '{STATEMENT_TIMEOUT}'")
            actions = sweep(session)
            session.commit()
    except Exception:
        logger.exception("run dispatch pass failed; the next pass retries")
        return False
    LAST_SUCCESS.set_to_current_time()
    if actions:
        logger.info("run dispatch pass took %d actions", actions)
    return True


__all__ = ["INTERVAL_SECONDS", "LAST_SUCCESS", "run_pass", "start_run_dispatch_loop"]
