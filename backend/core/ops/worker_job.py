"""Run broker deliveries in one Job execution, then release the container.

A delivery whose run claim was refused did no work (a duplicate offer for a run
that finished or that another delivery owns; see
``backend.core.runtime.delivery_outcome``). It does not count toward the Job's
work budget: the container acknowledges it and takes the next, so a backlog of
stale duplicates drains in milliseconds each instead of one container start
each.

An execution holds at most one unacknowledged ready-queue delivery per actor
thread, across all of its queues (``DeliveryCapacity``). Anything it has not
started stays in Redis, where KEDA counts it and another execution can take it.
Dramatiq's own prefetch is per queue, so without the shared cap an execution
consuming six queues could hide up to six times its thread count.

Each lane has one admission policy (``LANE_POLICIES``). Materialization and
resolution keep their bounded reuse: a few deliveries within a short window.
The general lane keeps admitting while it has work, up to
``JOB_MULTI_THREAD_ADMISSION_SECONDS``, and stops admitting as soon as the
deployer publishes a newer release (``backend.core.ops.worker_release``).
Closing on a short timer would leave an execution with idle threads beside one
long delivery, and Azure counts that execution against the Job's
``maxExecutions`` until the delivery ends, so new work would wait behind it.
For the same reason a failed delivery closes admission only when nothing else
is running; it always makes the execution exit nonzero.
"""

from __future__ import annotations

import logging
import signal
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import dramatiq
from dramatiq.brokers.redis import RedisBroker, _RedisConsumer
from dramatiq.common import compute_backoff, dq_name

from backend.core.ops import worker_release
from backend.core.runtime import delivery_outcome

logger = logging.getLogger(__name__)

#: Upper bound on refused deliveries one container passes before it exits and
#: leaves the rest to the next execution.
MAX_NOOP_DELIVERIES = 2000
JOB_MAX_DELIVERIES = 10
JOB_REUSE_SECONDS = 300
#: How long a multi-thread execution admits new deliveries. A newer release
#: closes admission earlier; this bounds process lifetime when none arrives.
JOB_MULTI_THREAD_ADMISSION_SECONDS = 3600
#: How often a multi-thread execution checks for a newer release.
RELEASE_CHECK_SECONDS = 10.0

#: Queue sets a Job may consume. The previous general set remains accepted
#: while old templates and new images overlap during a release or rollback.
MATERIALIZATION_QUEUES = frozenset({"tabular_materialization"})
RESOLUTION_QUEUES = frozenset({"entity_resolution"})
GENERAL_QUEUES = frozenset(
    {
        "asset_graph",
        "background",
        "connectors",
        "modeling",
        "ontology_extraction",
        "ontology_facets",
    }
)
LEGACY_GENERAL_QUEUES = GENERAL_QUEUES | {"ontology_summary"}


@dataclass(frozen=True)
class LanePolicy:
    """How long one lane's execution keeps taking deliveries."""

    max_deliveries: int | None
    admission_seconds: float
    follows_releases: bool
    allows_threads: bool
    idle_seconds: float = 30


LANE_POLICIES = {
    MATERIALIZATION_QUEUES: LanePolicy(
        JOB_MAX_DELIVERIES, JOB_REUSE_SECONDS, follows_releases=False, allows_threads=False
    ),
    RESOLUTION_QUEUES: LanePolicy(
        1, JOB_REUSE_SECONDS, follows_releases=False, allows_threads=False
    ),
    GENERAL_QUEUES: LanePolicy(
        None,
        JOB_MULTI_THREAD_ADMISSION_SECONDS,
        follows_releases=True,
        allows_threads=True,
        idle_seconds=90,
    ),
}
LANE_POLICIES[LEGACY_GENERAL_QUEUES] = LANE_POLICIES[GENERAL_QUEUES]


class DeliveryCapacity:
    """Bound one execution's unacknowledged ready-queue deliveries.

    Each ready-queue consumer fetches only while the execution's total, across
    every queue, is below ``slots``. Closing stops all further fetches; what
    the execution already holds still runs. Delayed-queue consumers are not
    gated: a delayed message is never processed directly, it is re-enqueued on
    its ready queue once due, and their polling keeps the broker heartbeat
    alive while every ready consumer is waiting for a free thread.
    """

    def __init__(self, slots: int) -> None:
        if slots < 1:
            raise ValueError("Delivery capacity needs at least one slot")
        self.slots = slots
        self.lock = threading.Lock()
        self.open = True
        self._consumers: list[_CappedConsumer] = []

    def register(self, consumer: _CappedConsumer) -> None:
        with self.lock:
            self._consumers.append(consumer)

    def outstanding(self) -> int:
        """Deliveries fetched and not yet acknowledged, across every queue."""

        return sum(consumer.own_outstanding for consumer in list(self._consumers))

    def close(self) -> None:
        self.open = False

    def available(self) -> int:
        """Return free slots while this execution admits new deliveries."""
        with self.lock:
            return max(0, self.slots - self.outstanding()) if self.open else 0


class _CappedConsumer(_RedisConsumer):
    """A Redis consumer whose fetch size is the execution's free capacity."""

    def __init__(
        self,
        broker: RedisBroker,
        queue_name: str,
        timeout: int,
        *,
        capacity: DeliveryCapacity,
    ) -> None:
        # Dramatiq sleeps its miss backoff inside ``__next__``, which here runs
        # under the shared lock; a 1 ms ceiling makes that sleep zero, and the
        # real backoff happens after the lock is released.
        super().__init__(broker, queue_name, capacity.slots, timeout=1)
        self.capacity = capacity
        self.idle_backoff_ms = timeout
        self.idle_misses = 0
        capacity.register(self)

    @property
    def own_outstanding(self) -> int:
        return len(self.queued_message_ids) + len(self.message_cache)

    @property
    def outstanding_message_count(self) -> int:
        # Dramatiq fetches ``prefetch - outstanding_message_count`` messages.
        # Reporting the execution-wide count makes that the free capacity.
        if not self.capacity.open:
            return self.prefetch
        return self.capacity.outstanding()

    def __next__(self) -> Any:
        # Serialize each check-and-fetch so two queues cannot both claim the
        # same free slot.
        with self.capacity.lock:
            message = super().__next__()
        if message is None:
            self.idle_misses, backoff_ms = compute_backoff(
                self.idle_misses, max_backoff=self.idle_backoff_ms
            )
            time.sleep(backoff_ms / 1000)
        else:
            self.idle_misses = 0
        return message


def install_delivery_capacity(broker: dramatiq.Broker, capacity: DeliveryCapacity) -> None:
    """Make ``broker`` hand capacity-gated consumers to ready queues."""

    if not isinstance(broker, RedisBroker):
        raise TypeError("Worker Jobs require the Redis broker")

    def consume(queue_name: str, prefetch: int = 1, timeout: int = 5000) -> _RedisConsumer:
        if queue_name == dq_name(queue_name):
            return _RedisConsumer(broker, queue_name, prefetch, timeout)
        return _CappedConsumer(broker, queue_name, timeout, capacity=capacity)

    broker.consume = consume  # type: ignore[method-assign]


class BoundedDeliveries(dramatiq.Middleware):
    """Count deliveries across actor threads and close admission at its bounds."""

    def __init__(
        self,
        *,
        capacity: DeliveryCapacity,
        interrupted: threading.Event,
        max_deliveries: int | None,
        admission_seconds: float,
        max_noop_deliveries: int,
    ) -> None:
        self.capacity = capacity
        self.interrupted = interrupted
        self.lock = threading.Lock()
        #: Deliveries past ``before_process_message``. Middleware ahead of this
        #: one can skip a delivery before it is counted; settling that skip must
        #: not release a slot it never held. Keyed by the delivery object, not
        #: the message id: a fair-turn refusal re-offers the same message id,
        #: and another thread may take the copy before this skip settles.
        self._active: set[int] = set()
        self.failed = False
        self.noop_deliveries = 0
        self.max_noop_deliveries = max_noop_deliveries
        self.completed_deliveries = 0
        self.max_deliveries = max_deliveries
        self.admission_deadline = time.monotonic() + admission_seconds
        self.idle_since = time.monotonic()

    def before_process_message(self, broker: Any, message: Any) -> None:
        delivery_outcome.reset()
        with self.lock:
            self._active.add(id(message))
        logger.info("Job processing broker message %s", message.message_id)

    def after_process_message(
        self, broker: Any, message: Any, *, result: Any = None, exception: Any = None
    ) -> None:
        # Runs before Dramatiq acknowledges the delivery, so closing here also
        # keeps the freed slot from fetching another message.
        failed = exception is not None or message.failed
        refused = delivery_outcome.refused_only()
        with self.lock:
            if failed:
                self.failed = True
            elif refused:
                self.noop_deliveries += 1
            else:
                self.completed_deliveries += 1
            self._settle(message)
            if failed and self.active == 0:
                self.capacity.close()

    def after_skip_message(self, broker: Any, message: Any) -> None:
        # A fair-turn refusal (backend.workers.fair_admission) re-offered the
        # message and skipped it before this middleware's before hook ran: a
        # no-op, like a refused claim, so admission stays open for the next.
        refused = not message.failed and delivery_outcome.refused_only()
        with self.lock:
            if message.failed:
                self.failed = True
            if refused:
                self.noop_deliveries += 1
            else:
                # Any other skipped delivery ends admission in every lane.
                self.capacity.close()
            self._settle(message)

    @property
    def active(self) -> int:
        return len(self._active)

    def _settle(self, message: Any) -> None:
        self._active.discard(id(message))
        if not self._active:
            self.idle_since = time.monotonic()
        if (
            self.interrupted.is_set()
            # The refused delivery that exceeds the budget is the last one taken.
            or self.noop_deliveries > self.max_noop_deliveries
            or (
                self.max_deliveries is not None and self.completed_deliveries >= self.max_deliveries
            )
            or time.monotonic() >= self.admission_deadline
        ):
            self.capacity.close()

    def drained(self) -> bool:
        """No delivery is running, waiting for a thread, or unacknowledged.

        Holding the capacity lock excludes a fetch whose messages Redis has
        returned but the consumer has not yet recorded.
        """

        with self.capacity.lock, self.lock:
            return self.active == 0 and self.capacity.outstanding() == 0


def process_job(
    broker: dramatiq.Broker,
    *,
    queues: tuple[str, ...],
    interrupted: threading.Event,
    threads: int = 1,
    idle_seconds: float = 30,
    shutdown_seconds: float = 60,
    max_noop_deliveries: int = MAX_NOOP_DELIVERIES,
    max_deliveries: int | None = 1,
    reuse_seconds: float = JOB_REUSE_SECONDS,
    release_superseded: Callable[[], bool] | None = None,
    report_capacity: Callable[[DeliveryCapacity], Callable[[], None]] | None = None,
) -> int:
    """Keep normal broker middleware, including scope, retries and leases."""
    if (max_deliveries is not None and max_deliveries < 1) or reuse_seconds <= 0:
        raise ValueError("Job delivery count and reuse window must be positive")
    capacity = DeliveryCapacity(threads)
    install_delivery_capacity(broker, capacity)
    delivery = BoundedDeliveries(
        capacity=capacity,
        interrupted=interrupted,
        max_deliveries=max_deliveries,
        admission_seconds=reuse_seconds,
        max_noop_deliveries=max_noop_deliveries,
    )
    broker.add_middleware(delivery)
    worker = dramatiq.Worker(broker, queues=set(queues), worker_threads=threads, worker_timeout=100)
    worker.queue_prefetch = threads
    worker.delay_prefetch = 1
    worker.start()
    stop_capacity: Callable[[], None] | None = None
    next_release_check = time.monotonic()
    try:
        if report_capacity is not None:
            stop_capacity = report_capacity(capacity)
        while True:
            time.sleep(0.05)
            if interrupted.is_set():
                logger.warning("Job interrupted; handing active work back through the broker")
                return 143
            now = time.monotonic()
            if capacity.open and now >= delivery.admission_deadline:
                logger.info("Job admission window ended; finishing held deliveries")
                capacity.close()
            if capacity.open and release_superseded is not None and now >= next_release_check:
                next_release_check = now + RELEASE_CHECK_SECONDS
                if release_superseded():
                    logger.info("A newer worker release is published; finishing held deliveries")
                    capacity.close()
            if not delivery.drained():
                continue
            if capacity.open and now - delivery.idle_since < idle_seconds:
                continue
            logger.info(
                "Job finished after %d work deliveries and %d refused deliveries",
                delivery.completed_deliveries,
                delivery.noop_deliveries,
            )
            return 1 if delivery.failed else 0
    finally:
        if stop_capacity is not None:
            stop_capacity()
        worker.stop(timeout=int(shutdown_seconds * 1000))


def lane_policy(queues: tuple[str, ...], threads: int) -> LanePolicy:
    """The policy of the one lane this execution's queues name."""

    policy = LANE_POLICIES.get(frozenset(queues))
    if policy is None:
        raise ValueError("Worker Jobs must consume exactly one configured worker lane")
    if threads != 1 and not policy.allows_threads:
        raise ValueError("Materialization and resolution Jobs run one actor thread")
    return policy


def main() -> int:
    """Boot the same registered actors and middleware as continuous workers."""
    import os

    import redis

    from backend.config import settings
    from backend.core.ops.worker_capacity_signal import (
        start_capacity_heartbeat,
        valid_execution_name,
    )
    from backend.workers import broker

    queues = settings.worker_queue_names
    threads = settings.worker_threads
    if settings.worker_processes != 1:
        raise ValueError("Worker Jobs require one process")
    policy = lane_policy(queues, threads)
    release_superseded = (
        worker_release.superseded_check(broker.client, broker.namespace, settings.worker_release)
        if policy.follows_releases and settings.worker_release
        else None
    )
    execution = os.environ.get("CONTAINER_APP_JOB_EXECUTION_NAME")
    report_capacity = None
    if frozenset(queues) in (
        GENERAL_QUEUES,
        LEGACY_GENERAL_QUEUES,
        MATERIALIZATION_QUEUES,
    ) and valid_execution_name(execution):
        assert execution is not None

        def report_capacity(capacity: DeliveryCapacity) -> Callable[[], None]:
            client = redis.from_url(settings.redis_url, socket_connect_timeout=2, socket_timeout=2)
            return start_capacity_heartbeat(
                client,
                namespace=broker.namespace,
                execution=execution,
                available=capacity.available,
            )

    interrupted = threading.Event()
    previous = {}
    for signum in (signal.SIGTERM, signal.SIGINT):
        previous[signum] = signal.signal(signum, lambda *_: interrupted.set())
    try:
        broker.emit_after("process_boot")
        return process_job(
            broker,
            queues=queues,
            interrupted=interrupted,
            threads=threads,
            idle_seconds=policy.idle_seconds,
            shutdown_seconds=settings.worker_shutdown_grace_seconds,
            max_deliveries=policy.max_deliveries,
            reuse_seconds=policy.admission_seconds,
            release_superseded=release_superseded,
            report_capacity=report_capacity,
        )
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)


if __name__ == "__main__":
    raise SystemExit(main())
