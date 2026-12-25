"""Facet refreshes cannot block the standing summary consumer."""

from threading import Event
from uuid import uuid4

import dramatiq

from backend.tests.support.worker_job_helpers import broker_for
from backend.tests.support.worker_job_helpers import client as client
from backend.workers.ontology_summary import refresh_summary_projection
from backend.workers.property_facet_summary import refresh_property_facet_summary_actor


def test_summary_runs_while_facet_refresh_is_busy(client):
    broker = broker_for(client, uuid4().hex)
    facet_started, release_facet, summary_done = Event(), Event(), Event()

    def facet():
        facet_started.set()
        assert release_facet.wait(10)

    facet_actor = dramatiq.actor(
        facet,
        actor_name="facet_isolation",
        queue_name=refresh_property_facet_summary_actor.queue_name,
        broker=broker,
    )
    summary_actor = dramatiq.actor(
        summary_done.set,
        actor_name="summary_isolation",
        queue_name=refresh_summary_projection.queue_name,
        broker=broker,
    )
    facet_worker = dramatiq.Worker(
        broker, queues={facet_actor.queue_name}, worker_threads=1, worker_timeout=100
    )
    summary_worker = dramatiq.Worker(
        broker, queues={summary_actor.queue_name}, worker_threads=1, worker_timeout=100
    )
    facet_worker.start()
    summary_worker.start()
    try:
        facet_actor.send()
        assert facet_started.wait(5)
        summary_actor.send()
        assert summary_done.wait(5)
        assert not release_facet.is_set()
    finally:
        release_facet.set()
        facet_worker.stop()
        summary_worker.stop()


def test_old_queued_facet_delivery_runs_after_queue_move(client):
    namespace = uuid4().hex
    old_broker = broker_for(client, namespace)
    new_broker = broker_for(client, namespace)
    completed = Event()
    old = dramatiq.actor(
        completed.set, actor_name="facet_upgrade", queue_name="ontology_summary", broker=old_broker
    )
    current = dramatiq.actor(
        completed.set,
        actor_name="facet_upgrade",
        queue_name=refresh_property_facet_summary_actor.queue_name,
        broker=new_broker,
    )
    dramatiq.actor(
        lambda: None, actor_name="summary_upgrade", queue_name="ontology_summary", broker=new_broker
    )
    old.send()
    worker = dramatiq.Worker(
        new_broker,
        queues={"ontology_summary", current.queue_name},
        worker_threads=1,
        worker_timeout=100,
    )
    worker.start()
    try:
        assert completed.wait(5)
    finally:
        worker.stop()
