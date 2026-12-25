"""Short-lived availability for worker Job executions."""

from __future__ import annotations

import logging
import re
import threading
from collections.abc import Callable

import redis

logger = logging.getLogger(__name__)
HEARTBEAT_SECONDS = 1.0
HEARTBEAT_TTL_SECONDS = 5
_EXECUTION_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def valid_execution_name(value: object) -> bool:
    return isinstance(value, str) and _EXECUTION_NAME.fullmatch(value) is not None


def capacity_key(namespace: str, execution: str) -> str:
    # Retain this key spelling while existing general-worker executions drain.
    return f"{namespace}:general-worker-capacity:{execution}"


def start_capacity_heartbeat(
    client: redis.Redis, *, namespace: str, execution: str, available: Callable[[], int]
) -> Callable[[], None]:
    """Report current free delivery slots; expiry handles an interrupted worker."""
    key = capacity_key(namespace, execution)
    stop = threading.Event()

    def run() -> None:
        try:
            while not stop.is_set():
                try:
                    client.set(key, available(), ex=HEARTBEAT_TTL_SECONDS)
                except redis.RedisError:
                    logger.warning("Could not publish worker capacity", exc_info=True)
                stop.wait(HEARTBEAT_SECONDS)
        finally:
            try:
                client.delete(key)
            except redis.RedisError:
                logger.warning("Could not clear worker capacity", exc_info=True)
            client.close()

    thread = threading.Thread(target=run, name="worker-capacity", daemon=True)
    thread.start()

    def close() -> None:
        stop.set()
        thread.join(timeout=3)
        if thread.is_alive():
            logger.warning("Worker capacity heartbeat did not stop promptly")

    return close
