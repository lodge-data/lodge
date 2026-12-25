"""Demand signals cover Azure's running-execution deduction without consuming work."""

from __future__ import annotations

import threading
import uuid
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from threading import Event
from types import SimpleNamespace

import dramatiq
import httpx
import pytest

from backend.core.ops import general_worker_scaling as scaling
from backend.core.ops import worker_job
from backend.tests.support.worker_job_helpers import broker_for
from backend.tests.support.worker_job_helpers import client as client


@pytest.mark.parametrize("queue", ["background", "ontology_facets"])
def test_ready_work_requests_one_job_beyond_the_draining_execution(client, monkeypatch, queue):
    namespace = uuid.uuid4().hex
    ready = f"{namespace}:{queue}"
    signal = f"{namespace}:{scaling.SIGNAL_QUEUE}"
    client.rpush(ready, "delivery")
    monkeypatch.setattr(scaling, "_running_executions", lambda _path: [("old", None)])

    assert scaling.refresh_scale_signal(client, namespace, "/approved/job/executions")
    # KEDA divides the largest raw list by the common target, then subtracts
    # the one execution still running.
    assert client.llen(signal) == scaling.SIGNAL_TARGET + 1
    assert client.lrange(ready, 0, -1) == [b"delivery"]
    assert 0 < client.ttl(signal) <= scaling.SIGNAL_TTL_SECONDS


def test_waiting_delivery_runs_while_an_old_execution_drains(client, monkeypatch):
    namespace = uuid.uuid4().hex
    old_broker = broker_for(client, namespace)
    current_broker = broker_for(client, namespace)
    started, admission_closed, newer, finish_old, completed = (Event() for _ in range(5))
    results = []

    def work(value):
        if value == "old":
            started.set()
            assert finish_old.wait(timeout=15)
        else:
            completed.set()

    old_actor = dramatiq.actor(
        work, actor_name="scale_test", queue_name="ontology_facets", broker=old_broker
    )
    dramatiq.actor(
        work, actor_name="scale_test", queue_name="ontology_facets", broker=current_broker
    )

    def superseded():
        return newer.is_set()

    original_close = worker_job.DeliveryCapacity.close

    def close(capacity):
        original_close(capacity)
        admission_closed.set()

    monkeypatch.setattr(worker_job, "RELEASE_CHECK_SECONDS", 0.01)
    monkeypatch.setattr(worker_job.DeliveryCapacity, "close", close)
    monkeypatch.setattr(scaling, "_running_executions", lambda _path: [("old", None)])
    old_actor.send("old")
    thread = threading.Thread(
        target=lambda: results.append(
            worker_job.process_job(
                old_broker,
                queues=("ontology_facets",),
                interrupted=Event(),
                release_superseded=superseded,
            )
        )
    )
    thread.start()
    try:
        assert started.wait(timeout=3)
        newer.set()
        assert admission_closed.wait(timeout=3)
        old_actor.send("new")
        assert client.llen(f"{namespace}:ontology_facets") == 1
        assert scaling.refresh_scale_signal(client, namespace, "/approved/job/executions")
        assert client.llen(f"{namespace}:{scaling.SIGNAL_QUEUE}") == scaling.SIGNAL_TARGET + 1
        assert (
            worker_job.process_job(
                current_broker, queues=("ontology_facets",), interrupted=Event(), idle_seconds=0.1
            )
            == 0
        )
        assert completed.is_set() and not finish_old.is_set()
    finally:
        finish_old.set()
        thread.join(timeout=5)
    assert not thread.is_alive() and results == [0]


def test_demand_disappears_if_the_worker_takes_the_message_during_the_azure_read(
    client, monkeypatch
):
    namespace = uuid.uuid4().hex
    ready = f"{namespace}:connectors"
    signal = f"{namespace}:{scaling.SIGNAL_QUEUE}"
    client.rpush(ready, "delivery")
    client.rpush(signal, "stale")

    def running(_path):
        client.delete(ready)
        return [("old", None)]

    monkeypatch.setattr(scaling, "_running_executions", running)
    assert not scaling.refresh_scale_signal(client, namespace, "/approved/job/executions")
    assert client.exists(signal) == 0


def test_rollout_pause_wins_a_race_with_the_azure_read(client, monkeypatch):
    namespace = uuid.uuid4().hex
    ready = f"{namespace}:ontology_facets"
    signal = f"{namespace}:{scaling.SIGNAL_QUEUE}"
    client.rpush(ready, "delivery")

    def running(_path):
        client.set(scaling.pause_key(scaling.GENERAL_JOB_FENCE), "rollout")
        return [("old", None)]

    monkeypatch.setattr(scaling, "_running_executions", running)
    assert not scaling.refresh_scale_signal(client, namespace, "/approved/job/executions")
    assert client.exists(signal) == 0
    assert client.lrange(ready, 0, -1) == [b"delivery"]


def test_idle_queue_clears_the_signal_without_calling_azure(client, monkeypatch):
    namespace = uuid.uuid4().hex
    signal = f"{namespace}:{scaling.SIGNAL_QUEUE}"
    client.rpush(signal, "stale")
    monkeypatch.setattr(
        scaling, "_running_executions", lambda _path: pytest.fail("unexpected call")
    )

    assert not scaling.refresh_scale_signal(client, namespace, "/approved/job/executions")
    assert client.exists(signal) == 0


@pytest.mark.parametrize("running", [0, 1, 3, 4, 5])
def test_signal_requests_capacity_without_exceeding_the_existing_job_ceiling(
    client, monkeypatch, running
):
    namespace = uuid.uuid4().hex
    client.rpush(f"{namespace}:asset_graph", "delivery")
    monkeypatch.setattr(
        scaling, "_running_executions", lambda _path: [(f"old-{i}", None) for i in range(running)]
    )

    assert scaling.refresh_scale_signal(client, namespace, "/approved/job/executions")
    signal = client.llen(f"{namespace}:{scaling.SIGNAL_QUEUE}")
    # KEDA selects the largest raw list across rules before applying the
    # common target. Another ready or delayed queue must not mask demand.
    for competing in (0, 4, 8, 9, 40, 100):
        maximum = max(signal, competing)
        desired = (maximum + scaling.SIGNAL_TARGET - 1) // scaling.SIGNAL_TARGET
        created = max(0, min(desired, 5) - running)
        assert (created > 0) == (running < 5)


@pytest.mark.parametrize("running", [0, 1, 3, 4, 5])
@pytest.mark.parametrize("lengths", [(1, 0), (8, 1), (8, 8), (9, 16), (100, 100)])
def test_signal_combines_ready_queues_and_respects_the_job_ceiling(
    client, monkeypatch, running, lengths
):
    namespace = uuid.uuid4().hex
    queues = [f"{namespace}:asset_graph", f"{namespace}:connectors"]
    for queue, length in zip(queues, lengths):
        if length:
            client.rpush(queue, *(["delivery"] * length))
    monkeypatch.setattr(
        scaling, "_running_executions", lambda _path: [(f"old-{i}", None) for i in range(running)]
    )

    assert scaling.refresh_scale_signal(client, namespace, "/approved/job/executions")
    signal = client.llen(f"{namespace}:{scaling.SIGNAL_QUEUE}")
    assert signal == running * scaling.SIGNAL_TARGET + sum(lengths)
    desired = (signal + scaling.SIGNAL_TARGET - 1) // scaling.SIGNAL_TARGET
    created = max(0, min(desired, 5) - running)
    expected = min(max(0, 5 - running), (sum(lengths) + 7) // 8)
    assert created == expected
    assert [client.llen(queue) for queue in queues] == list(lengths)


def test_signal_uses_the_queue_lengths_at_publication_time(client, monkeypatch):
    namespace = uuid.uuid4().hex
    ready = f"{namespace}:asset_graph"
    client.rpush(ready, "delivery")

    def running(_path):
        client.rpush(ready, *(["delivery"] * 8))
        return [("old", None)]

    monkeypatch.setattr(scaling, "_running_executions", running)
    assert scaling.refresh_scale_signal(client, namespace, "/approved/job/executions")
    assert client.llen(f"{namespace}:{scaling.SIGNAL_QUEUE}") == scaling.SIGNAL_TARGET + 9


def test_signal_caps_only_synthetic_tokens_for_a_large_backlog(client, monkeypatch):
    namespace = uuid.uuid4().hex
    ready = f"{namespace}:connectors"
    backlog = scaling.SIGNAL_TARGET * scaling.MAX_SIGNAL_EXECUTIONS + 1
    client.rpush(ready, *(["delivery"] * backlog))
    monkeypatch.setattr(
        scaling, "_running_executions", lambda _path: [(f"old-{i}", None) for i in range(101)]
    )

    assert scaling.refresh_scale_signal(client, namespace, "/approved/job/executions")
    assert client.llen(f"{namespace}:{scaling.SIGNAL_QUEUE}") == 2 * (backlog - 1)
    assert client.llen(ready) == backlog


def test_scheduler_does_not_start_a_monitor_for_an_unapproved_job(monkeypatch):
    monkeypatch.setattr(scaling.settings, "general_workers_job", "not-approved")
    monkeypatch.setattr(scaling, "_collection_path", lambda _job: None)
    monkeypatch.setattr(
        scaling.redis, "from_url", lambda *_a, **_k: pytest.fail("unexpected Redis")
    )
    scaling.start_scale_monitor()()


def test_scheduler_stops_and_closes_its_monitor(monkeypatch):
    seen, closed = Event(), Event()

    class Client:
        def close(self):
            closed.set()

    monkeypatch.setattr(scaling.settings, "general_workers_job", "approved")
    monkeypatch.setattr(scaling, "_collection_path", lambda _job: "/approved/job/executions")
    monkeypatch.setattr(scaling.redis, "from_url", lambda *_a, **_k: Client())
    monkeypatch.setattr(scaling, "refresh_scale_signal", lambda *_a: seen.set())
    stop = scaling.start_scale_monitor()
    assert seen.wait(timeout=2)
    stop()
    assert closed.is_set()


def test_job_path_is_limited_to_the_configured_execution_allowlist(monkeypatch):
    subscription = str(uuid.uuid4())
    monkeypatch.setattr(scaling.settings, "worker_recovery_azure_subscription_id", subscription)
    monkeypatch.setattr(scaling.settings, "worker_recovery_azure_resource_group", "workers")
    monkeypatch.setattr(scaling.settings, "worker_recovery_azure_jobs", "allowed-job")
    assert scaling._collection_path("allowed-job") == (
        f"/subscriptions/{subscription}/resourceGroups/workers/providers/"
        "Microsoft.App/jobs/allowed-job/executions"
    )
    assert scaling._collection_path("other-job") is None
    assert scaling._collection_path("allowed-job/../../other") is None


def test_existing_general_job_environment_configures_the_monitor(monkeypatch):
    from backend.config import Settings

    monkeypatch.setenv("LODGE_GENERAL_WORKERS_JOB", "allowed-job")
    assert Settings(_env_file=None).general_workers_job == "allowed-job"


def test_scheduler_stops_the_monitor_even_when_its_loop_fails(monkeypatch):
    from backend.workers import scheduler_runtime

    stopped, materialization_stopped, disposed = Event(), Event(), Event()
    monkeypatch.setattr(scheduler_runtime.signal, "signal", lambda *_a: None)
    monkeypatch.setattr(scheduler_runtime, "start_metrics_server", lambda: None)
    monkeypatch.setattr(scheduler_runtime, "mark_worker_process", lambda: None)
    monkeypatch.setattr(scheduler_runtime, "scheduler_access_scope", nullcontext)
    monkeypatch.setattr(
        scheduler_runtime,
        "create_system_engine",
        lambda **_k: SimpleNamespace(dispose=disposed.set),
    )
    monkeypatch.setattr(scaling, "start_scale_monitor", lambda: stopped.set)
    monkeypatch.setattr(
        scaling, "start_materialization_scale_monitor", lambda: materialization_stopped.set
    )

    def fail(*_args):
        raise RuntimeError("scheduler failed")

    monkeypatch.setattr(scheduler_runtime, "_run_loop", fail)
    with pytest.raises(RuntimeError, match="scheduler failed"):
        scheduler_runtime.run_scheduler(lambda _session: (), tick_seconds=1)
    assert stopped.is_set() and materialization_stopped.is_set() and disposed.is_set()


def test_monitor_clears_demand_after_a_provider_failure(monkeypatch):
    cleared, closed = Event(), Event()
    deleted = []

    class Client:
        def delete(self, key):
            deleted.append(key)
            cleared.set()

        def close(self):
            closed.set()

    def fail(*_args):
        raise RuntimeError("provider unavailable")

    monkeypatch.setattr(scaling.settings, "general_workers_job", "approved")
    monkeypatch.setattr(scaling.settings, "worker_broker_namespace", "test-broker")
    monkeypatch.setattr(scaling, "_collection_path", lambda _job: "/approved/job/executions")
    monkeypatch.setattr(scaling.redis, "from_url", lambda *_a, **_k: Client())
    monkeypatch.setattr(scaling, "refresh_scale_signal", fail)
    stop = scaling.start_scale_monitor()
    assert cleared.wait(timeout=2)
    stop()
    assert deleted == [f"test-broker:{scaling.SIGNAL_QUEUE}"] and closed.is_set()


def test_azure_execution_pages_count_only_nonterminal_jobs(monkeypatch):
    path = "/subscriptions/s/resourceGroups/g/providers/Microsoft.App/jobs/j/executions"
    first = f"https://management.azure.com{path}"
    second = f"{first}?page=2"
    old = datetime.now(UTC) - timedelta(minutes=2)
    recent = datetime.now(UTC)
    pages = [
        {
            "value": [
                {
                    "name": "old-execution",
                    "properties": {"status": "Running", "startTime": old.isoformat()},
                },
                {"properties": {"status": "Failed"}},
            ],
            "nextLink": second,
        },
        {
            "value": [
                {
                    "name": "new-execution",
                    "properties": {"status": "Processing", "startTime": recent.isoformat()},
                },
                {
                    "name": "../untrusted",
                    "properties": {"status": "Unknown", "startTime": recent.isoformat()},
                },
            ]
        },
    ]
    seen = []

    class Client:
        def __init__(self, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def get(self, url, **_kwargs):
            seen.append(url)
            return httpx.Response(200, json=pages.pop(0), request=httpx.Request("GET", url))

    monkeypatch.setattr(scaling.httpx, "Client", Client)
    monkeypatch.setattr(
        scaling,
        "_credential",
        lambda: SimpleNamespace(get_token=lambda _: SimpleNamespace(token="test")),
    )
    assert scaling._running_executions(path) == [
        ("old-execution", old),
        ("new-execution", recent),
        (None, None),
    ]
    assert seen == [first, second]


def test_azure_pagination_cannot_send_credentials_to_an_untrusted_origin(monkeypatch):
    path = "/subscriptions/s/resourceGroups/g/providers/Microsoft.App/jobs/j/executions"

    class Client:
        def __init__(self, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def get(self, url, **_kwargs):
            return httpx.Response(
                200,
                json={"value": [], "nextLink": "https://untrusted.invalid/next"},
                request=httpx.Request("GET", url),
            )

    monkeypatch.setattr(scaling.httpx, "Client", Client)
    monkeypatch.setattr(
        scaling,
        "_credential",
        lambda: SimpleNamespace(get_token=lambda _: SimpleNamespace(token="test")),
    )
    with pytest.raises(ValueError, match="untrusted"):
        scaling._running_executions(path)
