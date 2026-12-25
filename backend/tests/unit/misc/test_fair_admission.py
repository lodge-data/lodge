"""Connector and pipeline deliveries take fair turns across tenants.

Without them, one tenant's timer-started pipelines can hold every worker slot
while another tenant's manual sync waits.
"""

from __future__ import annotations

import threading
import time
import uuid
from datetime import datetime, timezone

import dramatiq
import fakeredis
import pytest
from dramatiq.brokers.redis import RedisBroker
from dramatiq.middleware import Retries, SkipMessage

from backend.core.jobs import work_priority
from backend.core.ops.worker_job import process_job
from backend.core.runtime import delivery_outcome
from backend.core.runtime.fair_turns import BACKGROUND, INTERACTIVE, Service, fair_order
from backend.tests.support.worker_job_helpers import client as client
from backend.workers import TenantContextMiddleware
from backend.workers import fair_admission as fair
from backend.workers.fair_admission import (
    FairShareMiddleware,
    RunningSlots,
    WaitingMessage,
    WorkPriorityMiddleware,
    owed_turn,
)

pytestmark = pytest.mark.unit

TIMER_TENANT = uuid.uuid4()
MANUAL_TENANT = uuid.uuid4()


def _waiting(tenant: uuid.UUID, *, priority: int = BACKGROUND, age: int = 0) -> WaitingMessage:
    return WaitingMessage(
        id=uuid.uuid4().hex,
        tenant_id=tenant,
        priority=priority,
        created_at=datetime.fromtimestamp(1_000_000 + age, tz=timezone.utc),
    )


def test_interactive_work_is_dealt_ahead_of_background_work() -> None:
    timers = [_waiting(TIMER_TENANT, age=index) for index in range(3)]
    manual = _waiting(MANUAL_TENANT, priority=INTERACTIVE, age=10)

    order = fair_order([*timers, manual], tenant_service={})

    assert order[0] is manual
    assert order[1:] == timers


def test_tenant_holding_fewer_slots_goes_first_within_a_class() -> None:
    busy, idle = uuid.uuid4(), uuid.uuid4()
    first = _waiting(busy, age=0)
    later = _waiting(idle, age=5)

    order = fair_order(
        [first, later], tenant_service={busy: Service(live=3), idle: Service(live=0)}
    )

    assert order == [later, first]


def test_delivery_from_a_tenant_over_its_share_is_owed_to_a_waiting_tenant() -> None:
    delivered = _waiting(TIMER_TENANT, age=0)
    other = _waiting(MANUAL_TENANT, age=5)

    holder = owed_turn(delivered, [other], {TIMER_TENANT: 3})

    assert holder == other


def test_equal_shares_keep_broker_order() -> None:
    delivered = _waiting(TIMER_TENANT, age=0)
    other = _waiting(MANUAL_TENANT, age=5)

    assert owed_turn(delivered, [other], {TIMER_TENANT: 1, MANUAL_TENANT: 1}) is None


def test_a_tenants_own_interactive_work_goes_before_its_timers() -> None:
    delivered = _waiting(TIMER_TENANT, age=0)
    own_manual = _waiting(TIMER_TENANT, priority=INTERACTIVE, age=5)

    assert owed_turn(delivered, [own_manual], {}) == own_manual


def test_interactive_work_over_its_tenants_share_is_dealt_as_background() -> None:
    scripted, timers = uuid.uuid4(), uuid.uuid4()
    manual = _waiting(scripted, priority=INTERACTIVE, age=0)
    timer = _waiting(timers, age=5)

    order = fair_order(
        [manual, timer], tenant_service={scripted: Service(live=5), timers: Service(live=1)}
    )

    assert order == [timer, manual]


def test_scripted_interactive_work_does_not_push_back_a_tenant_under_its_share() -> None:
    scripted, timers = uuid.uuid4(), uuid.uuid4()
    delivered = _waiting(timers, age=0)
    manual = _waiting(scripted, priority=INTERACTIVE, age=5)

    assert owed_turn(delivered, [manual], {scripted: 5, timers: 1}) is None


def test_interactive_work_within_its_share_still_goes_first() -> None:
    delivered = _waiting(TIMER_TENANT, age=0)
    manual = _waiting(MANUAL_TENANT, priority=INTERACTIVE, age=5)

    holder = owed_turn(delivered, [manual], {TIMER_TENANT: 3, MANUAL_TENANT: 2})

    assert holder == manual


def test_nobody_waiting_lets_one_tenant_use_every_slot() -> None:
    delivered = _waiting(TIMER_TENANT)

    assert owed_turn(delivered, [], {TIMER_TENANT: 40}) is None


class _FakeBroker:
    def __init__(self) -> None:
        self.client = fakeredis.FakeRedis()
        self.namespace = "test-" + uuid.uuid4().hex
        self.enqueued: list[dramatiq.Message] = []

    def queue(self, message: dramatiq.Message) -> str:
        redis_id = uuid.uuid4().hex
        stored = message.copy(options={**message.options, "redis_message_id": redis_id})
        self.client.hset(f"{self.namespace}:{message.queue_name}.msgs", redis_id, stored.encode())
        self.client.rpush(f"{self.namespace}:{message.queue_name}", redis_id)
        return redis_id

    def enqueue(self, message: dramatiq.Message) -> None:
        self.enqueued.append(message)


def _message(tenant: uuid.UUID, *, interactive: bool = False, queue: str = "connectors"):
    options: dict[str, object] = {"tenant_id": str(tenant), "redis_message_id": uuid.uuid4().hex}
    if interactive:
        options[work_priority.OPTION] = time.time() + 600
    return dramatiq.Message(
        queue_name=queue, actor_name="process_connector_sync", args=(), kwargs={}, options=options
    )


def test_refused_delivery_is_reoffered_and_recorded_as_a_no_op() -> None:
    broker = _FakeBroker()
    middleware = FairShareMiddleware()
    broker.queue(_message(MANUAL_TENANT, interactive=True))
    delivered = _message(TIMER_TENANT)

    with pytest.raises(SkipMessage):
        middleware.before_process_message(broker, delivered)

    assert [message.message_id for message in broker.enqueued] == [delivered.message_id]
    assert delivery_outcome.refused_only()
    middleware.after_skip_message(broker, delivered)
    assert RunningSlots(broker.client, broker.namespace).live("connectors", time.time()) == {}


def test_admitted_delivery_holds_a_running_slot_until_it_finishes() -> None:
    broker = _FakeBroker()
    middleware = FairShareMiddleware()
    delivered = _message(TIMER_TENANT)
    slots = RunningSlots(broker.client, broker.namespace)

    middleware.before_process_message(broker, delivered)

    assert slots.live("connectors", time.time()) == {TIMER_TENANT: 1}
    middleware.after_process_message(broker, delivered)
    assert slots.live("connectors", time.time()) == {}
    assert broker.enqueued == []


def test_other_queues_are_untouched() -> None:
    broker = _FakeBroker()
    middleware = FairShareMiddleware()
    broker.queue(_message(MANUAL_TENANT, interactive=True, queue="maintenance"))

    middleware.before_process_message(broker, _message(TIMER_TENANT, queue="maintenance"))

    assert broker.enqueued == []


def test_unreadable_queue_admits_in_broker_order(monkeypatch: pytest.MonkeyPatch) -> None:
    broker = _FakeBroker()
    middleware = FairShareMiddleware()

    def broken(*_args, **_kwargs):
        raise ConnectionError("redis down")

    monkeypatch.setattr(fair, "waiting_messages", broken)

    middleware.before_process_message(broker, _message(TIMER_TENANT))

    assert broker.enqueued == []


def test_waiting_message_stops_holding_the_turn_after_the_grace(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    broker = _FakeBroker()
    middleware = FairShareMiddleware()
    broker.queue(_message(MANUAL_TENANT, interactive=True))
    clock = [1000.0]
    monkeypatch.setattr(fair.time, "monotonic", lambda: clock[0])
    with pytest.raises(SkipMessage):
        middleware.before_process_message(broker, _message(TIMER_TENANT))

    clock[0] += fair.HOLD_GRACE_SECONDS + fair.DECISION_TTL_SECONDS + 1
    middleware.before_process_message(broker, _message(TIMER_TENANT))

    assert len(broker.enqueued) == 1


def test_priority_mark_follows_the_chain_of_work_and_expires() -> None:
    middleware = WorkPriorityMiddleware()
    stamped = _message(TIMER_TENANT)

    with work_priority.interactive_scope():
        middleware.before_enqueue(None, stamped, None)
    follow_up = _message(TIMER_TENANT)
    middleware.before_process_message(None, stamped)
    middleware.before_enqueue(None, follow_up, None)
    middleware.after_process_message(None, stamped)
    background = _message(TIMER_TENANT)
    middleware.before_enqueue(None, background, None)

    assert work_priority.message_priority(stamped.options) == INTERACTIVE
    assert follow_up.options[work_priority.OPTION] == stamped.options[work_priority.OPTION]
    assert work_priority.OPTION not in background.options
    expired = {work_priority.OPTION: time.time() - 1}
    assert work_priority.message_priority(expired) == BACKGROUND
    for forged in (float("inf"), float("nan")):
        assert work_priority.message_priority({work_priority.OPTION: forged}) == BACKGROUND


@pytest.mark.parametrize("queue", ["connectors", "ontology_summary"])
@pytest.mark.parametrize("threads", [1, 2])
def test_job_runs_a_manual_sync_before_a_timer_backlog_queued_ahead_of_it(
    client, threads: int, queue: str
) -> None:
    """The real broker loop and Job: a refused delivery does not end the Job.

    A refusal skips the delivery before the Job counts it as active, so the
    Job must not release a slot it never took, or it would never drain.
    """

    broker = RedisBroker(
        client=client,
        namespace=uuid.uuid4().hex,
        middleware=[
            Retries(max_retries=0),
            TenantContextMiddleware(),
            WorkPriorityMiddleware(),
            FairShareMiddleware(),
        ],
    )
    executed: list[str] = []

    def sync(label: str) -> None:
        executed.append(label)

    actor = dramatiq.actor(sync, actor_name="sync", queue_name=queue, broker=broker)
    # The timer tenant already holds two slots on other workers.
    slots = RunningSlots(client, broker.namespace)
    for running in range(2):
        client.zadd(
            slots.key(queue),
            {f"{TIMER_TENANT}|other-worker-{running}": time.time() + 60},
        )
    for index in range(4):
        actor.send_with_options(args=(f"timer-{index}",), tenant_id=str(TIMER_TENANT))
    with work_priority.interactive_scope():
        actor.send_with_options(args=("manual",), tenant_id=str(MANUAL_TENANT))

    exit_code = process_job(
        broker,
        queues=(queue,),
        interrupted=threading.Event(),
        threads=threads,
        idle_seconds=1,
        max_deliveries=10,
    )

    assert exit_code == 0
    assert executed[0] == "manual"
    assert sorted(executed) == sorted(["manual", *(f"timer-{index}" for index in range(4))])
