"""Production queue isolation against the real Redis broker and worker."""

import threading
import time
import uuid

import dramatiq

from backend.core.ops import general_worker_scaling, worker_job
from backend.tests.support.worker_job_helpers import broker_for
from backend.tests.support.worker_job_helpers import client as client


def test_summary_work_waits_for_the_bounded_standing_worker(client):
    namespace = uuid.uuid4().hex
    broker = broker_for(client, namespace)
    seen = []
    lock = threading.Lock()
    active = 0
    peak = 0
    done = threading.Event()

    def summary(value):
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        time.sleep(0.02)
        with lock:
            seen.append(value)
            active -= 1
            if len(seen) == 9:
                done.set()

    actor = dramatiq.actor(summary, queue_name="ontology_summary", broker=broker)
    background = dramatiq.actor(seen.append, queue_name="background", broker=broker)
    for index in range(8):
        actor.send(index)
    actor.send_with_options(args=("delayed",), delay=500)
    background.send("general")

    assert worker_job.process_job(
        broker,
        queues=tuple(sorted(worker_job.GENERAL_QUEUES)),
        interrupted=threading.Event(),
        threads=8,
        idle_seconds=0.1,
    ) == 0
    assert seen == ["general"]
    seen.clear()
    assert client.llen(f"{namespace}:ontology_summary") == 8
    assert client.llen(f"{namespace}:ontology_summary.DQ") == 1

    warm_broker = broker_for(client, namespace)
    dramatiq.actor(summary, queue_name="ontology_summary", broker=warm_broker)
    worker = dramatiq.Worker(
        warm_broker, queues={"ontology_summary"}, worker_threads=1, worker_timeout=100
    )
    worker.start()
    try:
        assert done.wait(timeout=5)
    finally:
        worker.stop()
    assert sorted(seen, key=str) == sorted([*range(8), "delayed"], key=str)
    assert peak == 1


def test_summary_backlog_does_not_scale_general_jobs(client, monkeypatch):
    namespace = uuid.uuid4().hex
    client.rpush(f"{namespace}:ontology_summary", "delivery")
    monkeypatch.setattr(
        general_worker_scaling,
        "_running_executions",
        lambda _path: (_ for _ in ()).throw(AssertionError("unexpected Azure query")),
    )
    assert not general_worker_scaling.refresh_scale_signal(
        client, namespace, "/approved/job/executions"
    )
    assert client.llen(f"{namespace}:ontology_summary") == 1


def test_legacy_general_template_keeps_its_release_policy():
    current = worker_job.lane_policy(tuple(sorted(worker_job.GENERAL_QUEUES)), 8)
    previous = worker_job.lane_policy(tuple(sorted(worker_job.LEGACY_GENERAL_QUEUES)), 8)
    assert previous == current
    assert previous.follows_releases
