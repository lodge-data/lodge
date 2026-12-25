"""A stopped summary consumer must release the leases held by its actor."""

import threading
import time
from contextlib import contextmanager, nullcontext
from types import SimpleNamespace
from uuid import uuid4

import dramatiq
import pytest
from dramatiq.brokers.redis import RedisBroker
from dramatiq.middleware import Retries, ShutdownNotifications

from backend.core.ops.worker_job import process_job
from backend.modules.ontology.timeseries.summary_integrity import IntegrityProof
from backend.tests.support.worker_job_helpers import client as client
from backend.workers import ontology_summary, property_facet_summary, summary_integrity


@pytest.mark.parametrize("kind", ["projection", "integrity", "facet"])
def test_real_worker_shutdown_notifies_summary_actor_and_releases_lease(client, monkeypatch, kind):
    started = threading.Event()
    interrupted = threading.Event()
    released = threading.Event()

    def block(*_args, **_kwargs):
        started.set()
        while True:
            time.sleep(0.01)

    broker = RedisBroker(
        client=client,
        namespace=uuid4().hex,
        middleware=[Retries(max_retries=2), ShutdownNotifications()],
    )
    if kind == "projection":
        production_actor = ontology_summary.refresh_summary_projection
        monkeypatch.setattr(ontology_summary._runtime, "get_session", lambda: nullcontext(None))
        monkeypatch.setattr(ontology_summary, "refresh_summary_shape", block)
        monkeypatch.setattr(ontology_summary, "_client", lambda: client)
        queue_key = ontology_summary._queue_key("shape")
        client.set(queue_key, "1", ex=90)
        args = ({"_shape_id": "shape"}, None)
    elif kind == "integrity":
        production_actor = summary_integrity.verify_summary_integrity
        proof = IntegrityProof(uuid4(), uuid4(), None, frozenset({"season"}), frozenset(), "1")
        client.set(proof.lease_key, "token")
        monkeypatch.setattr(summary_integrity, "cache_client", lambda: client)
        monkeypatch.setattr(
            summary_integrity.runtime,
            "get_session",
            lambda: nullcontext(SimpleNamespace(execute=block)),
        )
        args = (str(proof.project_id), str(proof.tenant_id), None, ["season"], [], "1", "token")
    else:
        production_actor = property_facet_summary.refresh_property_facet_summary_actor

        @contextmanager
        def session():
            try:
                yield None
            finally:
                released.set()

        monkeypatch.setattr(property_facet_summary, "_facet_session", session)
        monkeypatch.setattr(
            "backend.modules.ontology.property_values.facet_summary.refresh_project_facet_summary",
            block,
        )
        args = (str(uuid4()),)

    actor = dramatiq.actor(
        production_actor.fn,
        actor_name=f"test_{kind}",
        queue_name=production_actor.queue_name,
        broker=broker,
        notify_shutdown=production_actor.options.get("notify_shutdown", False),
        max_retries=production_actor.options.get("max_retries", 0),
    )
    actor.send(*args)

    def stop_after_start():
        assert started.wait(5)
        interrupted.set()

    stopper = threading.Thread(target=stop_after_start)
    stopper.start()
    try:
        assert process_job(
            broker,
            queues=(production_actor.queue_name,),
            interrupted=interrupted,
            idle_seconds=0.1,
            shutdown_seconds=3,
        ) == 143
    finally:
        stopper.join(timeout=6)
    if kind == "projection":
        assert not client.exists(queue_key, f"{queue_key}:owner")
    elif kind == "facet":
        assert released.is_set()
    else:
        assert client.get(proof.lease_key) is None
    if kind == "facet":
        assert client.llen(f"{broker.namespace}:{production_actor.queue_name}.DQ") == 1
