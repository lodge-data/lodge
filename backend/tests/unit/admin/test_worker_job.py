"""One-shot execution against real Redis and the pinned Dramatiq runtime."""

from __future__ import annotations

import threading
import time
import uuid
from inspect import signature

import dramatiq
import pytest
from dramatiq.brokers.redis import RedisBroker
from dramatiq.middleware import Retries, Shutdown, ShutdownNotifications

from backend.core.ops.worker_job import process_job
from backend.tests.support.worker_job_helpers import broker_for
from backend.tests.support.worker_job_helpers import client as client


def test_one_execution_preserves_next_message_and_acknowledges_first(client):
    namespace = uuid.uuid4().hex
    seen = []
    first = broker_for(client, namespace)
    actor = dramatiq.actor(
        seen.append, actor_name="record", queue_name="materialization", broker=first
    )
    actor.send("one")
    actor.send("two")
    assert process_job(first, queues=("materialization",), interrupted=threading.Event()) == 0
    assert len(seen) == 1
    assert client.llen(f"{namespace}:materialization") == 1

    second = broker_for(client, namespace)
    dramatiq.actor(seen.append, actor_name="record", queue_name="materialization", broker=second)
    assert process_job(second, queues=("materialization",), interrupted=threading.Event()) == 0
    assert sorted(seen) == ["one", "two"]
    assert client.llen(f"{namespace}:materialization") == 0


def test_empty_queue_exits_without_waiting_for_future_jobs(client):
    broker = broker_for(client, uuid.uuid4().hex)
    dramatiq.actor(lambda: None, actor_name="empty", queue_name="materialization", broker=broker)
    start = time.monotonic()
    assert (
        process_job(
            broker, queues=("materialization",), interrupted=threading.Event(), idle_seconds=0.1
        )
        == 0
    )
    assert time.monotonic() - start < 3


@pytest.mark.parametrize("queue", ["materialization", "entity_resolution"])
def test_active_work_is_not_limited_by_empty_queue_timeout(client, queue):
    broker = broker_for(client, uuid.uuid4().hex)
    completed = threading.Event()

    def long_work():
        time.sleep(0.3)
        completed.set()

    actor = dramatiq.actor(long_work, queue_name=queue, broker=broker)
    actor.send()
    assert (
        process_job(broker, queues=(queue,), interrupted=threading.Event(), idle_seconds=0.1) == 0
    )
    assert completed.is_set()


def test_actor_failure_exits_nonzero_without_consuming_next_delivery(client):
    namespace = uuid.uuid4().hex
    broker = broker_for(client, namespace)

    def fail():
        raise RuntimeError("test job failure")

    actor = dramatiq.actor(fail, queue_name="materialization", broker=broker)
    actor.send()
    actor.send()
    assert process_job(broker, queues=("materialization",), interrupted=threading.Event()) == 1
    assert client.llen(f"{namespace}:materialization") == 1


def test_shutdown_notifies_actor_and_leaves_next_delivery(client):
    namespace = uuid.uuid4().hex
    broker = RedisBroker(
        client=client,
        namespace=namespace,
        middleware=[Retries(max_retries=0), ShutdownNotifications()],
    )
    broker.emit_after("process_boot")
    started = threading.Event()
    handed_off = threading.Event()
    interrupted = threading.Event()

    def work():
        started.set()
        try:
            while True:
                time.sleep(0.01)
        except Shutdown:
            handed_off.set()
            raise

    actor = dramatiq.actor(work, queue_name="materialization", broker=broker, notify_shutdown=True)
    actor.send()
    actor.send()

    def request_stop():
        assert started.wait(timeout=2)
        interrupted.set()

    stopper = threading.Thread(target=request_stop)
    stopper.start()
    try:
        assert (
            process_job(
                broker, queues=("materialization",), interrupted=interrupted, shutdown_seconds=2
            )
            == 143
        )
    finally:
        stopper.join(timeout=3)
    assert handed_off.is_set()
    assert client.llen(f"{namespace}:materialization") == 1


@pytest.mark.parametrize("queue", ["tabular_materialization", "entity_resolution"])
def test_main_processes_the_configured_queue_and_then_exits(client, monkeypatch, queue):
    import sys
    from types import SimpleNamespace

    from backend.config import settings
    from backend.core.ops import worker_job

    namespace = uuid.uuid4().hex
    broker = broker_for(client, namespace)
    seen = []
    actor = dramatiq.actor(seen.append, actor_name="record", queue_name=queue, broker=broker)
    actor.send("one")
    actor.send("two")
    monkeypatch.setitem(sys.modules, "backend.workers", SimpleNamespace(broker=broker))
    monkeypatch.setattr(settings, "worker_queues", queue)
    monkeypatch.setattr(settings, "worker_processes", 1)
    monkeypatch.setattr(settings, "worker_threads", 1)
    real_process_job = worker_job.process_job

    def bounded_process_job(*args, **kwargs):
        assert kwargs["idle_seconds"] == 30
        kwargs["idle_seconds"] = 0.1
        return real_process_job(*args, **kwargs)

    monkeypatch.setattr(worker_job, "process_job", bounded_process_job)
    assert worker_job.main() == 0
    expected = 2 if queue == "tabular_materialization" else 1
    assert len(seen) == expected
    assert client.llen(f"{namespace}:{queue}") == 2 - expected


def test_general_lane_preserves_other_queues_and_delayed_delivery(client, monkeypatch):
    import sys
    from types import SimpleNamespace

    from backend.config import settings
    from backend.core.ops import worker_job

    queues = tuple(sorted(worker_job.GENERAL_QUEUES))
    namespace = uuid.uuid4().hex
    seen = []
    broker = broker_for(client, namespace)
    actors = [
        dramatiq.actor(seen.append, actor_name=q, queue_name=q, broker=broker) for q in queues
    ]
    for actor in actors:
        actor.send(actor.queue_name)
    actors[1].send_with_options(args=("delayed",), delay=300)
    monkeypatch.setitem(sys.modules, "backend.workers", SimpleNamespace(broker=broker))
    monkeypatch.setattr(settings, "worker_queues", ",".join(queues))
    monkeypatch.setattr(settings, "worker_processes", 1)
    monkeypatch.setattr(settings, "worker_threads", 8)
    real_process_job = worker_job.process_job

    def bounded_process_job(*args, **kwargs):
        assert kwargs["idle_seconds"] == 90
        kwargs["idle_seconds"] = 0.5
        return real_process_job(*args, **kwargs)

    monkeypatch.setattr(worker_job, "process_job", bounded_process_job)
    assert worker_job.main() == 0
    assert sorted(seen) == sorted([*queues, "delayed"])
    assert all(
        client.llen(f"{namespace}:{q}{suffix}") == 0 for q in queues for suffix in ("", ".DQ")
    )


def test_future_delivery_survives_an_empty_execution(client):
    namespace = uuid.uuid4().hex
    broker = broker_for(client, namespace)
    actor = dramatiq.actor(
        lambda: None, actor_name="future", queue_name="connectors", broker=broker
    )
    actor.send_with_options(delay=60_000)
    assert (
        process_job(broker, queues=("connectors",), interrupted=threading.Event(), idle_seconds=0.1)
        == 0
    )
    assert client.llen(f"{namespace}:connectors.DQ") == 1


def test_facet_continuation_runs_before_the_general_worker_goes_idle(client):
    from backend.workers.property_facet_summary import CONTINUATION_DELAY_MS

    idle_seconds = signature(process_job).parameters["idle_seconds"].default
    assert CONTINUATION_DELAY_MS <= (idle_seconds - 5) * 1000
    broker = broker_for(client, uuid.uuid4().hex)
    seen = []

    def refresh():
        seen.append(time.monotonic())
        if len(seen) == 1:
            actor.send_with_options(delay=CONTINUATION_DELAY_MS)

    actor = dramatiq.actor(refresh, queue_name="ontology_summary", broker=broker)
    actor.send()
    assert process_job(
        broker,
        queues=("ontology_summary",),
        interrupted=threading.Event(),
        max_deliveries=2,
        reuse_seconds=60,
    ) == 0
    assert len(seen) == 2


def _claim_outcomes(seen, refused):
    """An actor that records a refused claim for the payloads in ``refused``."""

    from backend.core.runtime import delivery_outcome

    def work(payload):
        seen.append(payload)
        if payload in refused:
            delivery_outcome.record_refused()
        else:
            delivery_outcome.record_claimed()

    return work


def test_refused_deliveries_do_not_use_up_the_execution(client):
    """Stale duplicates drain in the same container until one claims a run."""

    namespace = uuid.uuid4().hex
    broker = broker_for(client, namespace)
    seen = []
    actor = dramatiq.actor(
        _claim_outcomes(seen, refused={"stale-1", "stale-2"}),
        actor_name="claims",
        queue_name="materialization",
        broker=broker,
    )
    for payload in ("stale-1", "stale-2", "real", "next"):
        actor.send(payload)

    assert process_job(broker, queues=("materialization",), interrupted=threading.Event()) == 0

    assert seen == ["stale-1", "stale-2", "real"]
    assert client.llen(f"{namespace}:materialization") == 1


def test_a_queue_of_only_refused_deliveries_drains_then_exits_idle(client):
    namespace = uuid.uuid4().hex
    broker = broker_for(client, namespace)
    seen = []
    actor = dramatiq.actor(
        _claim_outcomes(seen, refused={"a", "b", "c"}),
        actor_name="claims",
        queue_name="materialization",
        broker=broker,
    )
    for payload in ("a", "b", "c"):
        actor.send(payload)

    assert (
        process_job(
            broker, queues=("materialization",), interrupted=threading.Event(), idle_seconds=0.3
        )
        == 0
    )

    assert seen == ["a", "b", "c"]
    assert client.llen(f"{namespace}:materialization") == 0


def test_refused_deliveries_are_bounded_per_execution(client):
    namespace = uuid.uuid4().hex
    broker = broker_for(client, namespace)
    seen = []
    actor = dramatiq.actor(
        _claim_outcomes(seen, refused={"a", "b", "c", "d"}),
        actor_name="claims",
        queue_name="materialization",
        broker=broker,
    )
    for payload in ("a", "b", "c", "d"):
        actor.send(payload)

    assert (
        process_job(
            broker,
            queues=("materialization",),
            interrupted=threading.Event(),
            max_noop_deliveries=2,
        )
        == 0
    )

    assert seen == ["a", "b", "c"]
    assert client.llen(f"{namespace}:materialization") == 1


def test_a_delivery_that_claimed_and_was_refused_counts_as_work(client):
    """Only a delivery whose claims were all refused is passed."""

    from backend.core.runtime import delivery_outcome

    namespace = uuid.uuid4().hex
    broker = broker_for(client, namespace)
    seen = []

    def work(payload):
        seen.append(payload)
        delivery_outcome.record_refused()
        delivery_outcome.record_claimed()

    actor = dramatiq.actor(work, actor_name="mixed", queue_name="materialization", broker=broker)
    actor.send("one")
    actor.send("two")

    assert process_job(broker, queues=("materialization",), interrupted=threading.Event()) == 0

    assert seen == ["one"]
    assert client.llen(f"{namespace}:materialization") == 1


@pytest.mark.parametrize(
    ("maximum", "reuse_seconds", "work_seconds", "expected"),
    [(2, 60, 0, 2), (10, 0.1, 0.2, 1)],
)
def test_reuse_bounds_leave_next_delivery_without_interrupting_work(
    client, maximum, reuse_seconds, work_seconds, expected
):
    namespace = uuid.uuid4().hex
    broker = broker_for(client, namespace)
    seen = []

    def work(payload):
        time.sleep(work_seconds)
        seen.append(payload)

    actor = dramatiq.actor(work, queue_name="materialization", broker=broker)
    for payload in ("one", "two", "three"):
        actor.send(payload)
    assert (
        process_job(
            broker,
            queues=("materialization",),
            interrupted=threading.Event(),
            max_deliveries=maximum,
            reuse_seconds=reuse_seconds,
        )
        == 0
    )
    assert seen == ["one", "two", "three"][:expected]
    assert client.llen(f"{namespace}:materialization") == 3 - expected


def test_reused_execution_stops_on_failure_or_interruption(client):
    for mode in ("failure", "interruption"):
        namespace = uuid.uuid4().hex
        broker = broker_for(client, namespace)
        seen = []
        interrupted = threading.Event()

        def work(payload):
            seen.append(payload)
            if payload == "stop":
                if mode == "failure":
                    raise RuntimeError("test reused job failure")
                interrupted.set()

        actor = dramatiq.actor(work, queue_name="materialization", broker=broker)
        for payload in ("one", "stop", "next"):
            actor.send(payload)
        result = process_job(
            broker, queues=("materialization",), interrupted=interrupted, max_deliveries=10
        )
        assert result == (1 if mode == "failure" else 143)
        assert seen == ["one", "stop"]
        assert client.llen(f"{namespace}:materialization") == 1


def test_reused_execution_resets_claim_outcome_between_work_and_refusal(client):
    namespace = uuid.uuid4().hex
    broker = broker_for(client, namespace)
    seen = []
    actor = dramatiq.actor(
        _claim_outcomes(seen, refused={"stale"}),
        actor_name="claims",
        queue_name="materialization",
        broker=broker,
    )
    for payload in ("one", "stale", "two", "next"):
        actor.send(payload)
    assert (
        process_job(
            broker,
            queues=("materialization",),
            interrupted=threading.Event(),
            max_deliveries=2,
        )
        == 0
    )
    assert seen == ["one", "stale", "two"]
    assert client.llen(f"{namespace}:materialization") == 1


def test_reuse_window_expires_while_waiting_for_a_later_delivery(client):
    namespace = uuid.uuid4().hex
    broker = broker_for(client, namespace)
    seen = []

    def work(payload):
        seen.append(payload)
        if payload == "one":
            actor.send_with_options(args=("later",), delay=300)

    actor = dramatiq.actor(work, queue_name="materialization", broker=broker)
    actor.send("one")
    assert (
        process_job(
            broker,
            queues=("materialization",),
            interrupted=threading.Event(),
            max_deliveries=10,
            reuse_seconds=0.1,
            idle_seconds=2,
        )
        == 0
    )
    assert seen == ["one"]
    assert sum(client.llen(f"{namespace}:materialization{suffix}") for suffix in ("", ".DQ")) == 1


def test_native_memory_release_runs_between_reused_deliveries(client, monkeypatch):
    from backend.workers import process_lifecycle

    namespace = uuid.uuid4().hex
    broker = broker_for(client, namespace)
    trace = []
    monkeypatch.setattr(process_lifecycle, "release_native_memory", lambda: trace.append("release"))
    broker.add_middleware(process_lifecycle.WorkerProcessLifecycleMiddleware())
    actor = dramatiq.actor(trace.append, queue_name="materialization", broker=broker)
    actor.send("one")
    actor.send("two")
    assert (
        process_job(
            broker,
            queues=("materialization",),
            interrupted=threading.Event(),
            max_deliveries=2,
        )
        == 0
    )
    assert trace == ["one", "release", "two", "release"]
