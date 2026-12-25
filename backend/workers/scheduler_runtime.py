"""Scheduler process lifecycle and its bounded privileged database pool."""

from __future__ import annotations

import logging
import os
import signal
import time
from collections.abc import Callable

from prometheus_client import start_http_server
from sqlalchemy.engine import Engine
from sqlmodel import Session

from backend.core.observability.logging import quiet_noisy_sdk_loggers
from backend.workers.access_context import mark_worker_process, scheduler_access_scope
from backend.workers.system_database import create_system_engine

logger = logging.getLogger("lodge.scheduler")
_running = True


METRICS_PORT_ENV = "LODGE_SCHEDULER_METRICS_PORT"


def start_metrics_server() -> int | None:
    """Serve this process's Prometheus registry when a port is configured.

    The run-lifecycle sweep (``lodge_runs_by_phase``,
    ``lodge_run_recovery_dispatches_total`` and the stall/deadline/attempt-cap
    counters) executes in this process, so its metrics exist nowhere else.
    A bad port or a bind failure is logged loudly and must not stop the
    scheduler: ``up{job="lodge-scheduler"}`` alerts on the missing target.
    """

    raw = os.getenv(METRICS_PORT_ENV, "").strip()
    if not raw:
        return None
    try:
        port = int(raw)
        start_http_server(port)
    except (ValueError, OSError, OverflowError):  # Overflow: a port above 65535
        logger.exception(
            "Scheduler metrics endpoint disabled: cannot serve %s=%r", METRICS_PORT_ENV, raw
        )
        return None
    logger.info("Scheduler metrics served on :%d", port)
    return port


def _shutdown(*_args) -> None:
    global _running
    _running = False
    logger.info("Scheduler shutdown signal received")


def run_scheduler(tick: Callable[[Session], tuple[int, ...]], *, tick_seconds: int) -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    quiet_noisy_sdk_loggers()
    start_metrics_server()
    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)

    mark_worker_process()
    with scheduler_access_scope():
        from backend.core.ops.general_worker_scaling import (
            start_materialization_scale_monitor,
            start_scale_monitor,
        )
        from backend.core.ops.tasks.system.run_recovery import run_scheduled_run_recovery
        from backend.workers.access_governance import kick_held_records
        from backend.workers.access_hold_loop import start_access_hold_loop
        from backend.workers.run_dispatch_loop import start_run_dispatch_loop

        engine = create_system_engine(pool_size=2, max_overflow=2)
        stop_monitor: Callable[[], None] | None = None
        stop_materialization_monitor: Callable[[], None] | None = None
        stop_dispatch: Callable[[], None] | None = None
        stop_holds: Callable[[], None] | None = None
        try:
            # Run dispatch first and on its own thread: no tick task can hold it.
            stop_dispatch = start_run_dispatch_loop(run_scheduled_run_recovery)
            # Held records are hidden from every reader: clear them on their own thread too.
            stop_holds = start_access_hold_loop(kick_held_records)
            stop_monitor = start_scale_monitor()
            stop_materialization_monitor = start_materialization_scale_monitor()
            _run_loop(engine, tick, tick_seconds)
        finally:
            if stop_holds is not None:
                stop_holds()
            if stop_dispatch is not None:
                stop_dispatch()
            if stop_materialization_monitor is not None:
                stop_materialization_monitor()
            if stop_monitor is not None:
                stop_monitor()
            engine.dispose()
    logger.info("Scheduler stopped")


def _run_loop(
    engine: Engine, tick: Callable[[Session], tuple[int, ...]], tick_seconds: int
) -> None:
    logger.info("Scheduler started, tick=%ds", tick_seconds)

    while _running:
        try:
            with Session(engine) as session:
                (
                    syncs,
                    retry_recoveries,
                    tasks_run,
                    pipeline_runs,
                    goal_continuations,
                    model_runs,
                    model_serving,
                ) = tick(session)
                if syncs:
                    logger.info("Dispatched %d connector syncs", syncs)
                if retry_recoveries:
                    logger.info("Recovered %d connector retries", retry_recoveries)
                if pipeline_runs:
                    logger.info("Nudged %d managed pipeline runs", pipeline_runs)
                if goal_continuations:
                    logger.info(
                        "Dispatched %d agent goal continuations",
                        goal_continuations,
                    )
                if model_runs:
                    logger.info("Recovered %d model run messages", model_runs)
                if model_serving:
                    logger.info("Recovered %d model serving messages", model_serving)
                if tasks_run:
                    logger.info("Ran %d scheduled tasks", tasks_run)
        except Exception:
            logger.exception("Scheduler tick failed")

        # Break the sleep into 1-second intervals so SIGTERM is responsive.
        for _ in range(tick_seconds):
            if not _running:
                break
            time.sleep(1)
