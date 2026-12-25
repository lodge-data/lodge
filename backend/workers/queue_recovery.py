"""Promptly recover summary messages reserved by workers that have died."""

from __future__ import annotations

import logging
import threading
from typing import Any

import dramatiq
import redis
from dramatiq.brokers.redis import RedisBroker

from backend.core.runtime.pending_offers import maintenance_broker

logger = logging.getLogger(__name__)
RECOVERY_INTERVAL_SECONDS = 15
RECOVERY_QUEUES = frozenset({"ontology_summary"})


class QueueRecoveryMiddleware(dramatiq.Middleware):
    """Run the broker's normal stale-worker maintenance on a bounded cadence.

    Dramatiq normally samples maintenance on just one in a thousand broker
    operations. An idle queue may therefore leave an expired reservation out
    of the ready queue for many minutes. A short Redis lease makes this one
    check per queue across the worker fleet, even during overlapping releases.
    """

    def __init__(self, *, interval_seconds: int = RECOVERY_INTERVAL_SECONDS) -> None:
        if interval_seconds < 1:
            raise ValueError("Queue recovery interval must be positive")
        self.interval_seconds = interval_seconds
        self._workers: dict[Any, tuple[threading.Event, threading.Thread]] = {}
        self._lock = threading.Lock()

    def after_worker_boot(self, broker: Any, worker: Any) -> None:
        if not isinstance(broker, RedisBroker):
            return
        allowed = worker.consumer_whitelist
        queues = RECOVERY_QUEUES if allowed is None else RECOVERY_QUEUES.intersection(allowed)
        if not queues:
            return
        maintenance = maintenance_broker(broker)
        stop = threading.Event()
        thread = threading.Thread(
            target=self._run,
            args=(maintenance, tuple(sorted(queues)), stop),
            name="summary-queue-recovery",
            daemon=True,
        )
        with self._lock:
            if worker in self._workers:
                return
            self._workers[worker] = (stop, thread)
        thread.start()

    def before_worker_shutdown(self, broker: Any, worker: Any) -> None:
        with self._lock:
            entry = self._workers.pop(worker, None)
        if entry is not None:
            stop, thread = entry
            stop.set()
            thread.join(timeout=2)

    def _run(self, broker: RedisBroker, queues: tuple[str, ...], stop: threading.Event) -> None:
        try:
            while not stop.is_set():
                for queue in queues:
                    if stop.is_set():
                        return
                    try:
                        lease = f"{broker.namespace}:queue-recovery:{queue}"
                        if broker.client.set(lease, "1", nx=True, ex=self.interval_seconds):
                            broker.do_qsize(queue)
                    except (OSError, redis.RedisError) as exc:
                        logger.warning(
                            "Summary queue recovery unavailable (%s)", type(exc).__name__
                        )
                if stop.wait(self.interval_seconds):
                    return
        finally:
            try:
                broker.client.zrem(f"{broker.namespace}:__heartbeats__", broker.broker_id)
            except (OSError, redis.RedisError) as exc:
                logger.warning("Summary recovery heartbeat cleanup failed (%s)", type(exc).__name__)
