"""Which queued runs still have an undelivered broker offer.

Recovery re-offers a queued run whenever its dispatch reservation expires,
because silence used to mean a lost message. On a single-slot worker Job a
message legitimately waits behind a long run far longer than the two-minute
reservation, so each expiry added a duplicate. Recovery now asks the broker first and renews the
reservation without sending when the run's previous message is still queued, delayed or held by
a worker.

Several run kinds share a queue (materialization, property index and mapping
purge; branch runs and operation executions), so one sweep scans each queue
once and every kind reads its actor's share (``PendingOfferScan``).

A message held by a worker that died stays in the queue's hash, recorded only
in that worker's ack set, and Dramatiq returns it to the ready list on just
one broker call in a thousand. Counted as pending, it suppressed every resend
while nothing could deliver it: a materialization whose worker was killed sat
queued for hours. Each scan therefore first runs Dramatiq's own
dead-worker maintenance on the queue, which puts such messages back on the
ready list where a worker (and the Job's queue-length scaler) can see them.

The answer fails open. A broker that is not Redis, a scan past its entry or
time budget, or any error yields ``None`` (unknown), and recovery dispatches
exactly as before. A pending message older than the kind's ``max_duration``
is not trusted to still be deliverable, so its run is re-offered.

A delayed message moves to its ready list only inside a running consumer,
which holds it until its ``eta`` and then re-enqueues it. A scale-from-zero
Job starts executions for ready messages only, so a delayed offer with no
execution running (the metering middleware parks an over-allowance tenant's
delivery for 60 seconds) is never moved, while counting it as pending stopped
every resend. A delayed message more than ``OVERDUE_DELAYED_GRACE`` past its
``eta`` has no consumer holding it and is not pending: recovery offers the run
again on the ready list, where the Job's scaler sees it.
"""

from __future__ import annotations

import logging
import time
import uuid
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

import dramatiq
from dramatiq.brokers.redis import MAINTENANCE_SCALE, RedisBroker
from dramatiq.common import dq_name

logger = logging.getLogger(__name__)

_SCAN_BATCH = 500
#: Past either budget the scan answers "unknown" rather than a partial set,
#: which could suppress a needed send.
MAX_SCANNED_MESSAGES = 50_000
MAX_SCAN_SECONDS = 2.0
#: A live consumer re-enqueues a delayed message within its polling interval
#: of the ``eta``; past this the message is waiting for a consumer that is
#: not there.
OVERDUE_DELAYED_GRACE = timedelta(seconds=60)

#: actor name -> run id -> newest offer timestamp (ms)
_QueueOffers = dict[str, dict[uuid.UUID, float]]


@dataclass
class PendingOfferScan:
    """Undelivered offers per broker queue, read at most once per sweep."""

    _queues: dict[tuple[int, str], _QueueOffers | None] = field(default_factory=dict)

    def run_ids(self, actor: Any, *, max_age: timedelta) -> set[uuid.UUID] | None:
        """Run ids with an undelivered message for ``actor``, or ``None`` if unknown."""

        key = (id(actor.broker), actor.queue_name)
        if key not in self._queues:
            self._queues[key] = _scan_queue(actor.broker, actor.queue_name)
        offers = self._queues[key]
        if offers is None:
            return None
        oldest_ms = (time.time() - max_age.total_seconds()) * 1000
        return {
            run_id
            for run_id, offered_ms in offers.get(actor.actor_name, {}).items()
            if offered_ms >= oldest_ms
        }


def pending_offer_run_ids(actor: Any, *, max_age: timedelta) -> set[uuid.UUID] | None:
    """One-off read for a single actor; a sweep shares a ``PendingOfferScan``."""

    return PendingOfferScan().run_ids(actor, max_age=max_age)


def maintenance_broker(broker: RedisBroker) -> RedisBroker:
    """A broker on ``broker``'s connection whose every call runs maintenance.

    Maintenance is Dramatiq's own: it moves messages acknowledged-pending by
    workers whose heartbeat lapsed back to their queue. The separate broker
    leaves the live broker's settings alone and fetches nothing.
    """

    return RedisBroker(
        client=broker.client,
        namespace=broker.namespace,
        maintenance_chance=MAINTENANCE_SCALE,
        heartbeat_timeout=broker.heartbeat_timeout,
        dead_message_ttl=broker.dead_message_ttl,
    )


def requeue_dead_worker_messages(broker: RedisBroker, queue_name: str) -> None:
    """Return messages held by dead workers on ``queue_name`` to its ready lists."""

    maintenance = maintenance_broker(broker)
    try:
        for name in (queue_name, dq_name(queue_name)):
            maintenance.do_qsize(name)
    finally:
        # The calls registered the maintenance broker as a live worker.
        broker.client.zrem(f"{broker.namespace}:__heartbeats__", maintenance.broker_id)


def _scan_queue(broker: Any, queue_name: str) -> _QueueOffers | None:
    client = getattr(broker, "client", None)
    namespace = getattr(broker, "namespace", None)
    if client is None or namespace is None:
        return None
    offers: _QueueOffers = {}
    scanned = 0
    deadline = time.monotonic() + MAX_SCAN_SECONDS
    try:
        if isinstance(broker, RedisBroker):
            requeue_dead_worker_messages(broker, queue_name)
        # A queued or delayed message keeps its payload in the queue's hash
        # until acknowledged, including while a worker holds it. The dead-letter
        # queue is excluded: its messages will never be delivered.
        overdue_eta_ms = (time.time() - OVERDUE_DELAYED_GRACE.total_seconds()) * 1000
        for name in (queue_name, dq_name(queue_name)):
            delayed = name != queue_name
            for _message_id, raw in client.hscan_iter(
                f"{namespace}:{name}.msgs", count=_SCAN_BATCH
            ):
                scanned += 1
                if scanned > MAX_SCANNED_MESSAGES or time.monotonic() > deadline:
                    logger.warning(
                        "pending-offer scan of %s exceeded its budget; dispatching normally",
                        queue_name,
                    )
                    return None
                _record_offer(offers, raw, overdue_eta_ms=overdue_eta_ms if delayed else None)
    except Exception:  # noqa: BLE001 - unknown means dispatch as before
        logger.warning(
            "could not read pending offers for %s; recovery dispatches normally",
            queue_name,
            exc_info=True,
        )
        return None
    return offers


def _record_offer(offers: _QueueOffers, raw: bytes, *, overdue_eta_ms: float | None) -> None:
    try:
        message = dramatiq.Message.decode(raw)
        run_id = uuid.UUID(str(message.args[0]))
    except Exception:  # noqa: BLE001 - an unreadable payload offers nothing
        return
    eta = message.options.get("eta")
    if overdue_eta_ms is not None and isinstance(eta, (int, float)) and eta < overdue_eta_ms:
        # Overdue on the delayed list: no consumer holds it, nothing moves it.
        return
    by_run = offers.setdefault(message.actor_name, {})
    by_run[run_id] = max(by_run.get(run_id, 0.0), float(message.message_timestamp))


__all__ = [
    "MAX_SCANNED_MESSAGES",
    "MAX_SCAN_SECONDS",
    "OVERDUE_DELAYED_GRACE",
    "PendingOfferScan",
    "maintenance_broker",
    "pending_offer_run_ids",
    "requeue_dead_worker_messages",
]
