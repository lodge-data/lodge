"""Real Redis proves the scaler sees worker slots without delaying busy jobs."""

from __future__ import annotations

import threading
import time
import uuid
from datetime import UTC, datetime, timedelta

import dramatiq
import pytest
import redis

from backend.core.ops import general_worker_scaling as scaling
from backend.core.ops import worker_job
from backend.core.ops.worker_capacity_signal import capacity_key, start_capacity_heartbeat
from backend.tests.support.worker_job_helpers import broker_for
from backend.tests.support.worker_job_helpers import client as client


def test_scaler_waits_for_starting_workers_but_scales_if_they_are_busy(client, monkeypatch):
    namespace = uuid.uuid4().hex
    signal = f"{namespace}:{scaling.SIGNAL_QUEUE}"
    client.rpush(f"{namespace}:connectors", "one", "two", "three")
    executions = [("draining", None), ("starting", datetime.now(UTC))]
    monkeypatch.setattr(scaling, "_running_executions", lambda _path: executions)

    assert scaling.refresh_scale_signal(client, namespace, "/approved/job/executions")
    assert client.llen(signal) == 2 * scaling.SIGNAL_TARGET

    # A worker that has started and filled its slots needs more capacity now.
    client.set(capacity_key(namespace, "starting"), 0, ex=5)
    assert scaling.refresh_scale_signal(client, namespace, "/approved/job/executions")
    assert client.llen(signal) == 2 * scaling.SIGNAL_TARGET + 3

    # If it has free slots, give it the queued work without starting another.
    client.set(capacity_key(namespace, "starting"), 8, ex=5)
    assert scaling.refresh_scale_signal(client, namespace, "/approved/job/executions")
    assert client.llen(signal) == 2 * scaling.SIGNAL_TARGET

    # An execution that never reports readiness cannot block demand forever.
    client.delete(capacity_key(namespace, "starting"))
    executions[1] = ("starting", datetime.now(UTC) - timedelta(seconds=61))
    assert scaling.refresh_scale_signal(client, namespace, "/approved/job/executions")
    assert client.llen(signal) == 2 * scaling.SIGNAL_TARGET + 3


def test_worker_reports_free_slots_and_removes_heartbeat_when_it_finishes(client):
    namespace = uuid.uuid4().hex
    execution = "job-test"
    broker = broker_for(client, namespace)
    started = threading.Event()
    finish = threading.Event()
    result: list[int] = []

    @dramatiq.actor(broker=broker, queue_name="connectors", actor_name="capacity_work")
    def work():
        started.set()
        assert finish.wait(timeout=10)

    def report(capacity):
        heartbeat_client = redis.Redis(connection_pool=client.connection_pool)
        return start_capacity_heartbeat(
            heartbeat_client, namespace=namespace, execution=execution, available=capacity.available
        )

    work.send()
    thread = threading.Thread(
        target=lambda: result.append(
            worker_job.process_job(
                broker,
                queues=("connectors",),
                interrupted=threading.Event(),
                threads=1,
                idle_seconds=0.1,
                report_capacity=report,
            )
        )
    )
    thread.start()
    key = capacity_key(namespace, execution)
    try:
        assert started.wait(timeout=3)
        deadline = time.monotonic() + 4
        while client.get(key) != b"0" and time.monotonic() < deadline:
            time.sleep(0.02)
        assert client.get(key) == b"0"
        assert 0 < client.ttl(key) <= 5
    finally:
        finish.set()
        thread.join(timeout=5)
    assert not thread.is_alive() and result == [0]
    assert client.exists(key) == 0


def test_corrupt_or_stale_heartbeats_do_not_hide_work(client, monkeypatch):
    namespace = uuid.uuid4().hex
    client.rpush(f"{namespace}:background", "delivery")
    client.set(capacity_key(namespace, "old"), "bad", ex=5)
    monkeypatch.setattr(scaling, "_running_executions", lambda _path: [("old", None)])
    assert scaling.refresh_scale_signal(client, namespace, "/approved/job/executions")
    assert client.llen(f"{namespace}:{scaling.SIGNAL_QUEUE}") == scaling.SIGNAL_TARGET + 1


@pytest.mark.parametrize(
    ("queues", "threads"),
    [(worker_job.GENERAL_QUEUES, 8), (worker_job.MATERIALIZATION_QUEUES, 1)],
)
def test_job_main_wires_the_azure_execution_to_the_reporter(client, monkeypatch, queues, threads):
    import sys
    from types import SimpleNamespace

    from backend.config import settings
    from backend.core.ops import worker_capacity_signal

    namespace = uuid.uuid4().hex
    broker = broker_for(client, namespace)
    monkeypatch.setitem(sys.modules, "backend.workers", SimpleNamespace(broker=broker))
    monkeypatch.setattr(settings, "worker_queues", ",".join(sorted(queues)))
    monkeypatch.setattr(settings, "worker_processes", 1)
    monkeypatch.setattr(settings, "worker_threads", threads)
    monkeypatch.setattr(settings, "worker_release", "")
    monkeypatch.setenv("CONTAINER_APP_JOB_EXECUTION_NAME", "general-job-test")
    monkeypatch.setattr(redis, "from_url", lambda *_args, **_kwargs: client)
    seen = []

    def start(_client, *, namespace, execution, available):
        seen.append((namespace, execution, available()))
        return lambda: seen.append("stopped")

    def process(_broker, **kwargs):
        stop = kwargs["report_capacity"](worker_job.DeliveryCapacity(threads))
        stop()
        return 0

    monkeypatch.setattr(worker_capacity_signal, "start_capacity_heartbeat", start)
    monkeypatch.setattr(worker_job, "process_job", process)
    assert worker_job.main() == 0
    assert seen == [(namespace, "general-job-test", threads), "stopped"]
