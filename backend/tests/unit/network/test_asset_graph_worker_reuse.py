"""General worker executions retain queued work and pass empty asset drains."""

import sys
import threading
import uuid
from types import SimpleNamespace

import dramatiq
import pytest

from backend.config import settings
from backend.core.ops import worker_job
from backend.tests.support.worker_job_helpers import broker_for
from backend.tests.support.worker_job_helpers import client as client


def test_empty_asset_drains_do_not_spend_the_work_delivery_budget(client):
    from backend.workers.asset_graph import drain_asset_graph_queue

    namespace = uuid.uuid4().hex
    broker = broker_for(client, namespace)
    empty = dramatiq.actor(
        drain_asset_graph_queue.fn,
        actor_name="empty_drain",
        queue_name="asset_graph",
        broker=broker,
    )
    seen = []
    work = dramatiq.actor(seen.append, actor_name="map", queue_name="asset_graph", broker=broker)
    for _ in range(12):
        empty.send(0)
    work.send("map")

    assert (
        worker_job.process_job(
            broker, queues=("asset_graph",), interrupted=threading.Event(), max_deliveries=1
        )
        == 0
    )
    assert seen == ["map"]
    assert client.llen(f"{namespace}:asset_graph") == 0


def test_general_main_takes_every_ready_delivery_in_one_execution(client, monkeypatch):
    namespace = uuid.uuid4().hex
    broker = broker_for(client, namespace)
    seen = []
    actor = dramatiq.actor(seen.append, actor_name="map", queue_name="asset_graph", broker=broker)
    for index in range(11):
        actor.send(index)
    monkeypatch.setitem(sys.modules, "backend.workers", SimpleNamespace(broker=broker))
    monkeypatch.setattr(settings, "worker_queues", ",".join(sorted(worker_job.GENERAL_QUEUES)))
    monkeypatch.setattr(settings, "worker_processes", 1)
    monkeypatch.setattr(settings, "worker_threads", 1)

    real_process_job = worker_job.process_job

    def bounded_process_job(*args, **kwargs):
        return real_process_job(*args, **{**kwargs, "idle_seconds": 0.3})

    monkeypatch.setattr(worker_job, "process_job", bounded_process_job)
    assert worker_job.main() == 0
    # No ten-delivery bound: a busy general execution keeps admitting.
    assert seen == list(range(11))
    assert client.llen(f"{namespace}:asset_graph") == 0


@pytest.mark.parametrize("release,checked", [("", False), ("a" * 40, True)])
def test_general_main_checks_releases_only_when_its_template_names_one(
    client, monkeypatch, release, checked
):
    broker = broker_for(client, uuid.uuid4().hex)
    monkeypatch.setitem(sys.modules, "backend.workers", SimpleNamespace(broker=broker))
    monkeypatch.setattr(settings, "worker_queues", ",".join(sorted(worker_job.GENERAL_QUEUES)))
    monkeypatch.setattr(settings, "worker_processes", 1)
    monkeypatch.setattr(settings, "worker_threads", 8)
    monkeypatch.setattr(settings, "worker_release", release)
    received = {}

    def capture(*args, **kwargs):
        received.update(kwargs)
        return 0

    monkeypatch.setattr(worker_job, "process_job", capture)

    assert worker_job.main() == 0
    assert (received["release_superseded"] is not None) is checked
