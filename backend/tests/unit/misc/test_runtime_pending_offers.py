"""Recovery reads undelivered offers from the real Redis broker layout."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import time
import uuid
from datetime import timedelta
from pathlib import Path

import dramatiq
import pytest
import redis
from dramatiq.brokers.redis import RedisBroker
from dramatiq.brokers.stub import StubBroker
from dramatiq.middleware import Retries

from backend.core.runtime.pending_offers import pending_offer_run_ids

DAY = timedelta(days=1)


@pytest.fixture
def client():
    executable = shutil.which("redis-server")
    if executable is None:
        pytest.skip("requires host-native redis-server")
    with tempfile.TemporaryDirectory(prefix="lodge-offers-", dir="/tmp") as directory:
        socket = Path(directory) / "redis.sock"
        process = subprocess.Popen(
            [
                executable,
                "--port",
                "0",
                "--unixsocket",
                str(socket),
                "--save",
                "",
                "--appendonly",
                "no",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        connection = redis.Redis(unix_socket_path=str(socket))
        try:
            deadline = time.monotonic() + 3
            while not socket.exists():
                assert process.poll() is None
                assert time.monotonic() < deadline
                time.sleep(0.01)
            yield connection
        finally:
            connection.close()
            process.terminate()
            process.wait(timeout=3)


def _actors(client):
    broker = RedisBroker(
        client=client, namespace=uuid.uuid4().hex, middleware=[Retries(max_retries=0)]
    )
    run = dramatiq.actor(lambda run_id: None, actor_name="run", queue_name="lane", broker=broker)
    other = dramatiq.actor(
        lambda run_id: None, actor_name="other", queue_name="lane", broker=broker
    )
    return broker, run, other


def test_queued_and_delayed_offers_are_pending(client):
    _broker, run, other = _actors(client)
    queued, delayed, foreign = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    run.send(str(queued))
    run.send(str(queued))
    run.send_with_options(args=(str(delayed),), delay=600_000)
    other.send(str(foreign))

    assert pending_offer_run_ids(run, max_age=DAY) == {queued, delayed}


def test_an_overdue_delayed_offer_is_not_pending(client, monkeypatch):
    # The metering middleware parks a delivery on the delay queue; with no
    # consumer running, nothing moves it to the ready list the Job scales on.
    from backend.core.runtime import pending_offers

    monkeypatch.setattr(pending_offers, "OVERDUE_DELAYED_GRACE", timedelta(milliseconds=10))
    _broker, run, _other = _actors(client)
    stranded, ready, future = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    run.send_with_options(args=(str(stranded),), delay=1)
    run.send(str(ready))
    run.send_with_options(args=(str(future),), delay=600_000)
    time.sleep(0.05)

    # A ready offer stays pending however long it waits; only a delayed one
    # well past its due time is abandoned.
    assert pending_offer_run_ids(run, max_age=DAY) == {ready, future}


def test_a_dead_lettered_offer_is_not_pending(client):
    broker, run, _other = _actors(client)
    run.send(str(uuid.uuid4()))
    # Move it to the dead-letter queue the way a failed delivery does. The
    # Redis broker keys each message by its own redis_message_id.
    queue = f"{broker.namespace}:lane"
    ((redis_id, raw),) = client.hgetall(f"{queue}.msgs").items()
    client.lrem(queue, 1, redis_id)
    client.hdel(f"{queue}.msgs", redis_id)
    client.zadd(f"{queue}.XQ", {redis_id: time.time()})
    client.hset(f"{queue}.XQ.msgs", redis_id, raw)

    assert pending_offer_run_ids(run, max_age=DAY) == set()


def test_an_offer_older_than_the_kind_budget_is_not_trusted(client):
    _broker, run, _other = _actors(client)
    run.send(str(uuid.uuid4()))
    time.sleep(0.05)

    assert pending_offer_run_ids(run, max_age=timedelta(milliseconds=10)) == set()


def test_unreadable_payloads_and_non_uuid_arguments_offer_nothing(client):
    broker, run, _other = _actors(client)
    run.send("not-a-run-id")
    client.hset(f"{broker.namespace}:lane.msgs", "garbage", b"\x00not json")
    kept = uuid.uuid4()
    run.send(str(kept))

    assert pending_offer_run_ids(run, max_age=DAY) == {kept}


def test_a_broker_without_redis_is_unknown():
    broker = StubBroker()
    actor = dramatiq.actor(lambda run_id: None, actor_name="run", queue_name="lane", broker=broker)

    assert pending_offer_run_ids(actor, max_age=DAY) is None


def test_a_redis_failure_is_unknown(client):
    _broker, run, _other = _actors(client)
    client.close()
    run.broker.client = redis.Redis(unix_socket_path="/nonexistent/redis.sock")

    assert pending_offer_run_ids(run, max_age=DAY) is None


def _adopted_run_kinds() -> list:
    from backend.core.ops.tasks.system.run_recovery import ADOPTED_RUN_KINDS

    return list(ADOPTED_RUN_KINDS)


@pytest.mark.parametrize("kind", _adopted_run_kinds(), ids=lambda kind: kind.name)
def test_every_adopted_run_kind_names_the_actor_it_dispatches_to(kind) -> None:
    """Without it, recovery sends a duplicate every reservation expiry for that kind."""

    assert kind.offer_actor is not None, kind.name
    actor = kind.offer_actor()
    assert isinstance(actor, dramatiq.Actor), kind.name
    assert actor.queue_name


def test_kinds_sharing_a_queue_read_one_scan(client, monkeypatch):
    from backend.core.runtime import pending_offers

    _broker, run, other = _actors(client)
    mine, theirs = uuid.uuid4(), uuid.uuid4()
    run.send(str(mine))
    other.send(str(theirs))
    scans = []
    real = pending_offers._scan_queue
    monkeypatch.setattr(
        pending_offers,
        "_scan_queue",
        lambda broker, queue: scans.append(queue) or real(broker, queue),
    )
    shared = pending_offers.PendingOfferScan()

    assert shared.run_ids(run, max_age=DAY) == {mine}
    assert shared.run_ids(other, max_age=DAY) == {theirs}
    assert scans == ["lane"]


def test_a_scan_past_its_budget_is_unknown(client, monkeypatch):
    from backend.core.runtime import pending_offers

    _broker, run, _other = _actors(client)
    for _ in range(3):
        run.send(str(uuid.uuid4()))
    monkeypatch.setattr(pending_offers, "MAX_SCANNED_MESSAGES", 2)

    assert pending_offer_run_ids(run, max_age=DAY) is None


def test_an_offer_held_by_a_dead_worker_goes_back_on_the_ready_list(client):
    """A killed worker's message used to count as pending while nothing could
    deliver it, so recovery never re-offered its run."""

    broker, run, _other = _actors(client)
    dead = RedisBroker(client=client, namespace=broker.namespace, maintenance_chance=0)
    dead.declare_queue("lane")
    held, live = uuid.uuid4(), uuid.uuid4()
    run.send(str(held))
    consumer = dead.consume("lane", prefetch=1, timeout=100)
    message = next(consumer)
    assert message is not None
    message_id = message.options["redis_message_id"]
    run.send(str(live))
    client.zadd(f"{broker.namespace}:__heartbeats__", {dead.broker_id: (time.time() - 120) * 1000})
    assert client.lrange(f"{broker.namespace}:lane", 0, -1) != [message_id.encode()]

    assert pending_offer_run_ids(run, max_age=DAY) == {held, live}
    ready = client.lrange(f"{broker.namespace}:lane", 0, -1)
    assert message_id.encode() in ready
    assert not client.sismember(f"{broker.namespace}:__acks__.{dead.broker_id}.lane", message_id)
    # Neither the dead worker nor the scan's maintenance broker stays registered.
    heartbeats = {
        member.decode() for member in client.zrange(f"{broker.namespace}:__heartbeats__", 0, -1)
    }
    assert heartbeats <= {broker.broker_id}


def test_an_offer_held_by_a_live_worker_stays_with_it(client):
    broker, run, _other = _actors(client)
    worker = RedisBroker(client=client, namespace=broker.namespace, maintenance_chance=0)
    worker.declare_queue("lane")
    held = uuid.uuid4()
    run.send(str(held))
    message = next(worker.consume("lane", prefetch=1, timeout=100))
    assert message is not None
    message_id = message.options["redis_message_id"]

    assert pending_offer_run_ids(run, max_age=DAY) == {held}
    assert client.llen(f"{broker.namespace}:lane") == 0
    assert client.sismember(f"{broker.namespace}:__acks__.{worker.broker_id}.lane", message_id)
