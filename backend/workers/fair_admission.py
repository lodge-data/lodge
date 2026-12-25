"""Fair turns across tenants for message-driven shared queues.

Connector syncs and managed-pipeline advances drain through one broker queue
each, shared by every tenant, and the broker hands deliveries out first in,
first out. One tenant's timer-started pipelines could overlap constantly and hold
every worker slot, so another tenant's manual sync waited behind them.

This is the broker-message form of the materialization Job's fair turns
(``backend.modules.ontology.projection.fair_queue``): refuse and re-offer,
never swap. When a delivery arrives, the worker compares it with the
messages waiting in the same queue. If a waiting message is owed the turn
first, the delivery is re-offered at the back of its queue and skipped, and
the worker takes its next delivery. A message is owed the turn first when it
is interactive and the delivery is not (while its tenant is within its share
of the running slots), or when its tenant holds fewer running slots on the
queue (``backend.core.runtime.fair_turns``). With nobody
else waiting, a tenant may use every slot.

A worker never runs a different message than the one delivered: the message
carries the tenant, principal and branch scope it executes under, and the
tenant metering admits and charges (``ResourceMeteringMiddleware`` runs after
this one, so a refused delivery is never metered).

Running slots are counted in Redis, which every worker process and Job
replica shares: a sorted set per queue whose members are the running
deliveries, each scored with an expiry that a background thread renews. A
SIGKILLed worker's members lapse within ``RUNNING_TTL_SECONDS``.

Fairness is a preference, never a gate: any failure to read the queue or the
registry admits the delivery in broker order, exactly as before.
"""

from __future__ import annotations

import logging
import threading
import time
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import dramatiq
from dramatiq.middleware import SkipMessage

from backend.core.jobs import work_priority
from backend.core.runtime import delivery_outcome
from backend.core.runtime.fair_turns import Service, fair_order, owed_ahead

logger = logging.getLogger(__name__)

#: Queues whose deliveries take fair turns. Asset-graph work is queued as rows,
#: not messages, and takes its turns when the drain picks rows.
FAIR_QUEUES = frozenset({"connectors", "managed_pipelines", "ontology_summary"})

#: How many waiting messages at the head of a queue are compared with a
#: delivery. A tenant queued further back reaches this window as refused
#: deliveries move to the back.
SCAN_LIMIT = 200

#: How long one read of a queue's waiting messages and running slots is
#: reused across back-to-back deliveries in this process.
DECISION_TTL_SECONDS = 1.0

#: How long a waiting message may be owed the turn, as this process sees it,
#: before deliveries stop deferring to it. A message can sit at the head of
#: the ready list while no consumer can take it (a rollout pause holds every
#: delivery); without a bound every other delivery would be refused in a loop.
HOLD_GRACE_SECONDS = 30.0

RUNNING_TTL_SECONDS = 90
RUNNING_REFRESH_SECONDS = 30.0

#: Recorded in logs so a fair-turn deferral reads differently from metering.
DEFERRED_REASON = "another tenant or interactive work holds the next fair turn"


@dataclass(frozen=True)
class WaitingMessage:
    """One queued delivery, as fair-turn ordering sees it."""

    id: str
    tenant_id: uuid.UUID | None
    priority: int
    created_at: datetime | None

    @property
    def project_id(self) -> uuid.UUID | None:
        # Messages carry no project. Each tenant is one group.
        return self.tenant_id


@dataclass(frozen=True)
class _Snapshot:
    waiting: tuple[WaitingMessage, ...]
    live: dict[uuid.UUID | None, int]
    expires: float


def parse_tenant(raw: object) -> uuid.UUID | None:
    if raw is None:
        return None
    try:
        return uuid.UUID(str(raw))
    except (TypeError, ValueError):
        return None


def _tenant_token(tenant_id: uuid.UUID | None) -> str:
    return str(tenant_id) if tenant_id is not None else "-"


def _created_at(message: dramatiq.Message) -> datetime | None:
    timestamp = getattr(message, "message_timestamp", None)
    if not isinstance(timestamp, (int, float)):
        return None
    return datetime.fromtimestamp(timestamp / 1000, tz=timezone.utc)


def as_waiting(message: dramatiq.Message, *, now: float) -> WaitingMessage:
    options = message.options
    return WaitingMessage(
        id=str(options.get("redis_message_id") or message.message_id),
        tenant_id=parse_tenant(options.get("tenant_id")),
        priority=work_priority.message_priority(options, now=now),
        created_at=_created_at(message),
    )


def owed_turn(
    delivered: WaitingMessage,
    waiting: Iterable[WaitingMessage],
    live: dict[uuid.UUID | None, int],
) -> WaitingMessage | None:
    """The waiting message owed the turn ahead of ``delivered``, if any.

    Ties go to the delivered message, so two tenants holding equal slots keep
    broker order and nothing is refused for nothing.
    """

    candidates = [delivered, *(item for item in waiting if item.id != delivered.id)]
    service = {tenant: Service(live=count) for tenant, count in live.items()}
    holder = fair_order(candidates, tenant_service=service)[0]
    if holder.id == delivered.id:
        return None
    ahead = owed_ahead(
        holder,
        delivered,
        tenant_service=service,
        waiting_tenants={candidate.tenant_id for candidate in candidates},
    )
    return holder if ahead else None


class RunningSlots:
    """Running deliveries per queue in Redis, renewed while they run."""

    def __init__(self, client: Any, namespace: str) -> None:
        self.client = client
        self.namespace = namespace
        self._mine: dict[str, str] = {}
        self._lock = threading.Lock()
        self._refresher: threading.Thread | None = None

    def key(self, queue_name: str) -> str:
        return f"{self.namespace}:fair:{queue_name}:running"

    def live(self, queue_name: str, now: float) -> dict[uuid.UUID | None, int]:
        key = self.key(queue_name)
        pipe = self.client.pipeline(transaction=False)
        pipe.zremrangebyscore(key, "-inf", now)
        pipe.zrangebyscore(key, now, "+inf")
        _pruned, members = pipe.execute()
        counts: dict[uuid.UUID | None, int] = {}
        for raw in members:
            member = raw.decode() if isinstance(raw, bytes) else str(raw)
            tenant = parse_tenant(member.split("|", 1)[0])
            counts[tenant] = counts.get(tenant, 0) + 1
        return counts

    def add(self, queue_name: str, delivery_id: str, tenant_id: uuid.UUID | None) -> str:
        member = f"{_tenant_token(tenant_id)}|{delivery_id}"
        self.client.zadd(self.key(queue_name), {member: time.time() + RUNNING_TTL_SECONDS})
        with self._lock:
            self._mine[member] = queue_name
        self._ensure_refresher()
        return member

    def remove(self, member: str) -> None:
        with self._lock:
            queue_name = self._mine.pop(member, None)
        if queue_name is not None:
            self.client.zrem(self.key(queue_name), member)

    def refresh(self) -> None:
        with self._lock:
            mine = dict(self._mine)
        expires = time.time() + RUNNING_TTL_SECONDS
        by_queue: dict[str, dict[str, float]] = {}
        for member, queue_name in mine.items():
            by_queue.setdefault(queue_name, {})[member] = expires
        for queue_name, members in by_queue.items():
            # XX: never resurrect a member a finished delivery just removed.
            self.client.zadd(self.key(queue_name), members, xx=True)

    def _ensure_refresher(self) -> None:
        with self._lock:
            if self._refresher is not None and self._refresher.is_alive():
                return
            self._refresher = threading.Thread(
                target=self._refresh_forever, name="fair-slots", daemon=True
            )
            self._refresher.start()

    def _refresh_forever(self) -> None:
        while True:
            time.sleep(RUNNING_REFRESH_SECONDS)
            try:
                self.refresh()
            except Exception:  # noqa: BLE001 - a lapsed slot only loosens fairness
                logger.warning("fair admission: could not renew running slots", exc_info=True)


class FairShareMiddleware(dramatiq.Middleware):
    """Refuse and re-offer a delivery that another waiting message is owed."""

    def __init__(self, *, queues: frozenset[str] = FAIR_QUEUES) -> None:
        self.queues = queues
        self._current = threading.local()
        self._snapshots: dict[str, _Snapshot] = {}
        self._held_since: dict[str, float] = {}
        self._lock = threading.Lock()
        self._slots: RunningSlots | None = None

    def _slots_for(self, broker: Any) -> RunningSlots:
        if self._slots is None:
            self._slots = RunningSlots(broker.client, broker.namespace)
        return self._slots

    def before_process_message(self, broker: Any, message: Any) -> None:
        self._current.member = None
        # A later middleware may skip this delivery before the Job's own
        # before hook resets the record; a stale "refused" must not survive.
        delivery_outcome.reset()
        if message.queue_name not in self.queues:
            return
        now = time.time()
        delivered = as_waiting(message, now=now)
        try:
            holder = self._owed_turn(broker, message.queue_name, delivered, now)
        except Exception:  # noqa: BLE001 - fairness is a preference; admit in broker order
            logger.warning("fair admission unavailable for %s", message.queue_name, exc_info=True)
            holder = None
        if holder is not None and self._reoffer(broker, message):
            logger.info(
                "Deferred message %s (%s) for %s: %s",
                message.message_id,
                message.actor_name,
                holder.id,
                DEFERRED_REASON,
            )
            delivery_outcome.record_refused()
            raise SkipMessage(DEFERRED_REASON)
        try:
            self._current.member = self._slots_for(broker).add(
                message.queue_name, delivered.id, delivered.tenant_id
            )
        except Exception:  # noqa: BLE001 - an uncounted slot only loosens fairness
            logger.warning("fair admission could not record a running slot", exc_info=True)
        with self._lock:
            # This delivery now holds a slot: count it in the cached read
            # rather than discarding it, so the next delivery reuses it.
            cached = self._snapshots.get(message.queue_name)
            if cached is not None:
                live = dict(cached.live)
                live[delivered.tenant_id] = live.get(delivered.tenant_id, 0) + 1
                self._snapshots[message.queue_name] = _Snapshot(
                    waiting=tuple(item for item in cached.waiting if item.id != delivered.id),
                    live=live,
                    expires=cached.expires,
                )

    def after_process_message(
        self, broker: Any, message: Any, *, result: Any = None, exception: Any = None
    ) -> None:
        self._release()

    def after_skip_message(self, broker: Any, message: Any) -> None:
        self._release()

    def _release(self) -> None:
        member = getattr(self._current, "member", None)
        self._current.member = None
        if member is None or self._slots is None:
            return
        try:
            self._slots.remove(member)
        except Exception:  # noqa: BLE001 - the member expires within RUNNING_TTL_SECONDS
            logger.warning("fair admission could not release a running slot", exc_info=True)

    def _reoffer(self, broker: Any, message: Any) -> bool:
        """Put the message at the back of its queue; False keeps it running here."""

        try:
            # A fresh Redis id per enqueue, so acknowledging this delivery
            # cannot remove the offer.
            broker.enqueue(message.copy())
        except Exception:  # noqa: BLE001 - never drop work to be fair
            logger.warning(
                "fair admission could not re-offer %s; running it now",
                message.message_id,
                exc_info=True,
            )
            return False
        return True

    def _owed_turn(
        self, broker: Any, queue_name: str, delivered: WaitingMessage, now: float
    ) -> WaitingMessage | None:
        snapshot = self._snapshot(broker, queue_name, now)
        if not snapshot.waiting:
            return None
        monotonic = time.monotonic()
        with self._lock:
            waiting_ids = {item.id for item in snapshot.waiting}
            for held in list(self._held_since):
                if held not in waiting_ids:
                    del self._held_since[held]
            eligible = [
                item
                for item in snapshot.waiting
                if monotonic - self._held_since.get(item.id, monotonic) <= HOLD_GRACE_SECONDS
            ]
        holder = owed_turn(delivered, eligible, snapshot.live)
        if holder is not None:
            with self._lock:
                self._held_since.setdefault(holder.id, monotonic)
        return holder

    def _snapshot(self, broker: Any, queue_name: str, now: float) -> _Snapshot:
        with self._lock:
            cached = self._snapshots.get(queue_name)
        if cached is not None and time.monotonic() < cached.expires:
            return cached
        snapshot = _Snapshot(
            waiting=tuple(waiting_messages(broker, queue_name, now=now)),
            live=self._slots_for(broker).live(queue_name, now),
            expires=time.monotonic() + DECISION_TTL_SECONDS,
        )
        with self._lock:
            self._snapshots[queue_name] = snapshot
        return snapshot


def waiting_messages(broker: Any, queue_name: str, *, now: float) -> list[WaitingMessage]:
    """The ready messages at the head of a Redis broker queue.

    Reads the broker's own layout: a list of Redis message ids and a hash of
    encoded messages. Delayed messages are not ready and are not read.
    """

    client = broker.client
    queue_key = f"{broker.namespace}:{queue_name}"
    ids = client.lrange(queue_key, 0, SCAN_LIMIT - 1)
    if not ids:
        return []
    waiting: list[WaitingMessage] = []
    for raw in client.hmget(f"{queue_key}.msgs", ids):
        if raw is None:
            # Fetched by another worker between the two reads.
            continue
        try:
            waiting.append(as_waiting(dramatiq.Message.decode(raw), now=now))
        except Exception:  # noqa: BLE001 - an unreadable message holds no turn
            logger.debug("fair admission skipped an undecodable message on %s", queue_name)
    return waiting


class WorkPriorityMiddleware(dramatiq.Middleware):
    """Carry the interactive mark across the queue boundary.

    Enqueue stamps the ambient mark (an HTTP request, or the message being
    processed) unless the message already carries one; processing restores
    it so follow-up messages inherit it. See ``backend.core.jobs.work_priority``.
    """

    def before_enqueue(self, broker: Any, message: Any, delay: Any) -> None:
        if work_priority.OPTION in message.options:
            return
        until = work_priority.current_interactive_until()
        if until is not None:
            message.options[work_priority.OPTION] = until

    def before_process_message(self, broker: Any, message: Any) -> None:
        work_priority.restore(message.options)

    def after_process_message(
        self, broker: Any, message: Any, *, result: Any = None, exception: Any = None
    ) -> None:
        work_priority.clear()

    def after_skip_message(self, broker: Any, message: Any) -> None:
        work_priority.clear()


__all__ = [
    "DECISION_TTL_SECONDS",
    "FAIR_QUEUES",
    "DEFERRED_REASON",
    "HOLD_GRACE_SECONDS",
    "RUNNING_TTL_SECONDS",
    "SCAN_LIMIT",
    "FairShareMiddleware",
    "RunningSlots",
    "WaitingMessage",
    "WorkPriorityMiddleware",
    "owed_turn",
    "waiting_messages",
]
