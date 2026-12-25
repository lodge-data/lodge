"""Drain leases: tell the deployer that long server-side work is in flight.

The deploy loop restarts app containers, which SIGKILLs whatever they are
running. ``scripts/deploy/auto_deploy.sh`` already waits for agent runs by polling
``run:active:*`` keys, but that covered ONLY agent conversations. Every other
long job -- tabular materialization of a 180K-row table, entity resolution,
projection rebuilds -- had no way to say "I am working", so a merge landing
mid-job killed it. On a fast-moving repo that is a routine occurrence, not an
edge case: a job longer than the gap between merges could never finish.

A drain lease is a heartbeat-refreshed Redis key under ``job:active:``:

- ``hold_drain_lease`` is a context manager wrapping a unit of work,
- the key carries a TTL and is refreshed from a background thread, so a
  SIGKILLed holder's lease expires instead of blocking deploys forever,
- the deploy gate waits on ``job:active:*`` alongside ``run:active:*``.

The scheduled-task runtime (``backend/core/ops/scheduled_tasks/runtime.py``)
holds one for every task run, capped at the task's running window, so the
nightly ``pg_dump`` holds the worker running it through a deploy instead of dying.

The value names the holder so the deployer can hold back only what it would
kill: ``<label> host=<hostname>`` maps to one on-box container (or to none,
for a batch-fleet replica), and ``resume=handoff`` marks work whose actor
returns its run to the queue on SIGTERM with completed phases kept. After a
bounded deferral the deployer restarts through resumable leases instead of
waiting on them (see docs/operations/zero-downtime-deploys.md).

Leases are advisory, never authorization: a lease does not make work correct
or safe, it only asks the deployer to wait its turn, for a bounded time.
"""

from __future__ import annotations

import logging
import os
import socket
import threading
import time
import uuid
from contextlib import contextmanager
from typing import Iterator

logger = logging.getLogger(__name__)

JOB_ACTIVE_PREFIX = "job:active:"

# Three missed refreshes means the holder is gone (SIGKILL, OOM, restart)
# and never reached its cleanup, matching the agent run-manager's convention.
LEASE_TTL_SECONDS = 90
LEASE_REFRESH_SECONDS = 30.0


# One client (and connection pool) per URL for the process: the scheduler
# takes a lease for every task it runs, dozens per minute.
_clients: dict[str, object] = {}


def _redis_client():
    """Return a sync Redis client, or None when Redis is unreachable.

    Deliberately fail-open: a job must never abort because the deploy
    coordination channel is down. Losing a lease costs an interrupted job
    on the next deploy, which is exactly the pre-lease behavior.
    """
    try:
        import redis

        url = os.environ.get("LODGE_REDIS_URL") or os.environ.get("REDIS_URL")
        if not url:
            from backend.config import settings

            url = getattr(settings, "redis_url", None)
        if not url:
            return None
        # Bounded: a black-holed Redis must not stall the run it merely
        # advertises.
        client = _clients.get(url)
        if client is None:
            client = redis.from_url(url, socket_connect_timeout=2, socket_timeout=2)
            _clients[url] = client
        return client
    except Exception:  # noqa: BLE001 - any client/import failure is fail-open
        logger.debug("drain lease: redis unavailable, proceeding without a lease")
        return None


def holder_tag() -> str:
    """The ``host=<hostname>`` token the deploy gate maps to a container."""

    return f"host={socket.gethostname()}"


@contextmanager
def hold_drain_lease(
    kind: str,
    *,
    label: str = "",
    resumable: bool = False,
    max_seconds: float | None = None,
) -> Iterator[str | None]:
    """Hold a drain lease for the duration of a block.

    ``kind`` is a coarse job class ("materialize", "resolution", ...) and
    ``label`` is free-form context surfaced in deploy logs. ``resumable`` may
    be set only by an actor declared with ``notify_shutdown`` whose
    interruption hands the run back to the queue without losing completed
    work. ``max_seconds`` bounds how long the lease may hold a deploy: once
    the block has run that long the refresher stops and the key expires
    within ``LEASE_TTL_SECONDS``, so a wedged unit of work releases the
    deploy even though its process is alive. Yields the lease key, or None
    when no lease could be taken (Redis down) so callers can log the degraded
    case without changing behavior.
    """
    client = _redis_client()
    if client is None:
        yield None
        return

    key = f"{JOB_ACTIVE_PREFIX}{kind}:{uuid.uuid4().hex[:12]}"
    payload = f"{label or kind} {holder_tag()}"
    if resumable:
        payload += " resume=handoff"
    try:
        client.set(key, payload, ex=LEASE_TTL_SECONDS)
    except Exception:  # noqa: BLE001
        logger.debug("drain lease: could not take %s, proceeding", key)
        yield None
        return

    stop = threading.Event()
    deadline = None if max_seconds is None else time.monotonic() + max_seconds

    def _refresh() -> None:
        while not stop.wait(LEASE_REFRESH_SECONDS):
            if deadline is not None and time.monotonic() >= deadline:
                logger.warning(
                    "drain lease %s (%s) reached its %.0fs cap; no longer holding deploys",
                    key,
                    payload,
                    max_seconds,
                )
                return
            try:
                client.expire(key, LEASE_TTL_SECONDS)
            except Exception:  # noqa: BLE001
                # A refresh failure just lets the lease lapse; the job keeps
                # running and is merely no longer protected.
                return

    # Daemon thread: an abandoned refresher must never keep the process alive.
    refresher = threading.Thread(target=_refresh, name="drain-lease", daemon=True)
    refresher.start()
    try:
        yield key
    finally:
        stop.set()
        try:
            client.delete(key)
        except Exception:  # noqa: BLE001
            # The TTL reclaims it; a failed delete only delays the next
            # deploy by at most LEASE_TTL_SECONDS.
            logger.debug("drain lease: could not release %s; TTL will reclaim", key)


__all__ = [
    "JOB_ACTIVE_PREFIX",
    "LEASE_REFRESH_SECONDS",
    "LEASE_TTL_SECONDS",
    "hold_drain_lease",
    "holder_tag",
]
