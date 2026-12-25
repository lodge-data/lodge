"""Multi-thread Job executions against real Redis and the pinned Dramatiq runtime."""

from __future__ import annotations

import threading
import time
import uuid

import dramatiq
import pytest

from backend.core.ops import worker_job, worker_release
from backend.core.ops.worker_job import process_job
from backend.tests.support.worker_job_helpers import broker_for
from backend.tests.support.worker_job_helpers import client as client

MULTI_THREAD = {"max_deliveries": None}


def _ready(client, namespace, queues):
    return sum(client.llen(f"{namespace}:{queue}") for queue in queues)


def test_threads_run_deliveries_from_several_queues_at_once(client):
    namespace = uuid.uuid4().hex
    broker = broker_for(client, namespace)
    lock = threading.Lock()
    running = {"now": 0, "peak": 0}
    seen = []

    def work(payload):
        with lock:
            running["now"] += 1
            running["peak"] = max(running["peak"], running["now"])
        time.sleep(0.3)
        with lock:
            running["now"] -= 1
            seen.append(payload)

    for queue in ("connectors", "asset_graph"):
        actor = dramatiq.actor(work, actor_name=f"work_{queue}", queue_name=queue, broker=broker)
        for index in range(3):
            actor.send(f"{queue}-{index}")

    result = process_job(
        broker,
        queues=("connectors", "asset_graph"),
        interrupted=threading.Event(),
        threads=4,
        idle_seconds=0.3,
        **MULTI_THREAD,
    )

    assert result == 0
    assert len(seen) == 6
    assert running["peak"] >= 3
    assert _ready(client, namespace, ("connectors", "asset_graph")) == 0


def test_an_execution_never_holds_more_deliveries_than_threads(client):
    """Unstarted work stays in Redis where KEDA and other executions see it."""

    namespace = uuid.uuid4().hex
    broker = broker_for(client, namespace)
    queues = ("connectors", "asset_graph", "background")
    release = threading.Event()
    both_running = threading.Event()
    lock = threading.Lock()
    started = []
    observed = []

    def work(payload):
        with lock:
            started.append(payload)
            holding = len(started) <= 2
            if len(started) == 2:
                both_running.set()
        if holding:
            release.wait(timeout=5)

    for queue in queues:
        actor = dramatiq.actor(work, actor_name=f"hold_{queue}", queue_name=queue, broker=broker)
        for index in range(4):
            actor.send(f"{queue}-{index}")

    def observe():
        assert both_running.wait(timeout=5)
        time.sleep(0.5)
        observed.append(_ready(client, namespace, queues))
        release.set()

    observer = threading.Thread(target=observe)
    observer.start()
    # Two threads, each held by one of the first two deliveries.
    result = process_job(
        broker,
        queues=queues,
        interrupted=threading.Event(),
        threads=2,
        idle_seconds=0.3,
        **MULTI_THREAD,
    )
    observer.join(timeout=5)

    assert result == 0
    assert observed == [12 - 2]
    assert _ready(client, namespace, queues) == 0


def test_a_failure_beside_running_work_keeps_admission_open(client):
    namespace = uuid.uuid4().hex
    broker = broker_for(client, namespace)
    seen = []
    admitted_after_failure = threading.Event()

    def work(payload):
        seen.append(payload)
        if payload == "after":
            admitted_after_failure.set()
        if payload == "long":
            # Still running when the failure lands, however slow the machine is.
            admitted_after_failure.wait(timeout=10)
        if payload == "fail":
            raise RuntimeError("test multi-thread failure")

    actor = dramatiq.actor(work, queue_name="connectors", broker=broker)
    for payload in ("long", "fail", "after"):
        actor.send(payload)

    result = process_job(
        broker,
        queues=("connectors",),
        interrupted=threading.Event(),
        threads=2,
        idle_seconds=0.3,
        **MULTI_THREAD,
    )

    assert result == 1
    assert sorted(seen) == ["after", "fail", "long"]
    assert client.llen(f"{namespace}:connectors") == 0


def test_a_failure_with_nothing_else_running_closes_admission(client):
    namespace = uuid.uuid4().hex
    broker = broker_for(client, namespace)
    seen = []

    def work(payload):
        seen.append(payload)
        raise RuntimeError("test multi-thread failure")

    actor = dramatiq.actor(work, queue_name="connectors", broker=broker)
    actor.send("fail")
    # The second message arrives only after the failure has settled.
    result = process_job(
        broker,
        queues=("connectors",),
        interrupted=threading.Event(),
        threads=2,
        idle_seconds=5,
        **MULTI_THREAD,
    )
    actor.send("later")

    assert result == 1
    assert seen == ["fail"]
    assert client.llen(f"{namespace}:connectors") == 1


def test_a_newer_release_stops_admission_but_finishes_held_work(client, monkeypatch):
    monkeypatch.setattr(worker_job, "RELEASE_CHECK_SECONDS", 0.05)
    namespace = uuid.uuid4().hex
    broker = broker_for(client, namespace)
    started = threading.Event()
    seen = []

    def work(payload):
        seen.append(payload)
        if payload == "long":
            started.set()
            time.sleep(0.5)

    actor = dramatiq.actor(work, queue_name="connectors", broker=broker)
    actor.send("long")
    superseded = worker_release.superseded_check(client, namespace, "a" * 40)

    def deploy():
        assert started.wait(timeout=5)
        worker_release.publish(client, namespace, "b" * 40)
        time.sleep(0.2)
        actor.send("after-release")

    deployer = threading.Thread(target=deploy)
    deployer.start()
    result = process_job(
        broker,
        queues=("connectors",),
        interrupted=threading.Event(),
        threads=2,
        idle_seconds=5,
        release_superseded=superseded,
        **MULTI_THREAD,
    )
    deployer.join(timeout=5)

    assert result == 0
    assert seen == ["long"]
    assert client.llen(f"{namespace}:connectors") == 1


def test_an_unchanged_release_keeps_admitting(client, monkeypatch):
    monkeypatch.setattr(worker_job, "RELEASE_CHECK_SECONDS", 0.05)
    namespace = uuid.uuid4().hex
    broker = broker_for(client, namespace)
    worker_release.publish(client, namespace, "a" * 40)
    seen = []
    actor = dramatiq.actor(seen.append, queue_name="connectors", broker=broker)
    for index in range(12):
        actor.send(index)

    result = process_job(
        broker,
        queues=("connectors",),
        interrupted=threading.Event(),
        threads=2,
        idle_seconds=0.3,
        release_superseded=worker_release.superseded_check(client, namespace, "a" * 40),
        **MULTI_THREAD,
    )

    assert result == 0
    assert sorted(seen) == list(range(12))


def test_interruption_hands_back_unstarted_work(client):
    namespace = uuid.uuid4().hex
    broker = broker_for(client, namespace)
    interrupted = threading.Event()
    seen = []

    def work(payload):
        seen.append(payload)
        interrupted.set()

    actor = dramatiq.actor(work, queue_name="connectors", broker=broker)
    for payload in range(6):
        actor.send(payload)

    result = process_job(
        broker,
        queues=("connectors",),
        interrupted=interrupted,
        threads=2,
        shutdown_seconds=2,
        **MULTI_THREAD,
    )

    assert result == 143
    assert len(seen) + client.llen(f"{namespace}:connectors") == 6


@pytest.mark.parametrize(
    ("queues", "threads", "allowed"),
    [
        (worker_job.GENERAL_QUEUES, 8, True),
        (worker_job.GENERAL_QUEUES, 1, True),
        (worker_job.MATERIALIZATION_QUEUES, 1, True),
        (worker_job.MATERIALIZATION_QUEUES, 2, False),
        (worker_job.RESOLUTION_QUEUES, 2, False),
        (frozenset({"connectors"}), 8, False),
        (worker_job.GENERAL_QUEUES | {"managed_pipelines"}, 8, False),
    ],
)
def test_only_the_general_lane_runs_several_threads(queues, threads, allowed):
    if allowed:
        worker_job.lane_policy(tuple(sorted(queues)), threads)
    else:
        with pytest.raises(ValueError):
            worker_job.lane_policy(tuple(sorted(queues)), threads)


def test_the_general_lane_keeps_admitting_while_single_thread_lanes_stay_bounded():
    general = worker_job.lane_policy(tuple(sorted(worker_job.GENERAL_QUEUES)), 8)
    assert general.max_deliveries is None
    assert general.follows_releases
    assert general.admission_seconds == worker_job.JOB_MULTI_THREAD_ADMISSION_SECONDS
    resolution = worker_job.lane_policy(("entity_resolution",), 1)
    assert (resolution.max_deliveries, resolution.follows_releases) == (1, False)
    assert resolution.admission_seconds == worker_job.JOB_REUSE_SECONDS


def test_release_marker_requires_a_full_commit_sha(client):
    with pytest.raises(ValueError):
        worker_release.publish(client, "ns", "abc123")


@pytest.mark.parametrize(
    ("own", "published", "superseded"),
    [
        ("a" * 40, None, False),
        ("a" * 40, "a" * 40, False),
        ("a" * 40, "b" * 40, True),
    ],
)
def test_release_marker_supersedes_only_a_known_different_build(client, own, published, superseded):
    namespace = uuid.uuid4().hex
    if published:
        worker_release.publish(client, namespace, published)
    assert worker_release.superseded_check(client, namespace, own)() is superseded


@pytest.mark.parametrize("own", ["", "a" * 10])
def test_a_release_check_needs_a_full_release_sha(client, own):
    with pytest.raises(ValueError):
        worker_release.superseded_check(client, "ns", own)


def test_an_unreadable_release_marker_keeps_admission_open():
    class Broken:
        def get(self, key):
            raise ConnectionError("redis unavailable")

    assert worker_release.superseded_check(Broken(), "ns", "a" * 40)() is False
