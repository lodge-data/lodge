"""A waiting reader can promote one already-queued summary refresh."""

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from uuid import uuid4

import dramatiq
from dramatiq.brokers.redis import RedisBroker
from dramatiq.middleware import Retries

from backend.core.jobs import work_priority
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ops.worker_job import process_job
from backend.modules.ontology.timeseries import summary_projection
from backend.modules.ontology.timeseries.summary_refresh_queue import promotion_key, queue_key
from backend.tests.support.worker_job_helpers import client as client
from backend.workers import TenantContextMiddleware, ontology_summary
from backend.workers.fair_admission import FairShareMiddleware, WorkPriorityMiddleware


def _descriptor():
    return {"_shape_id": uuid4().hex, "branch_id": None, "tenant_id": str(uuid4())}


def test_background_refresh_is_promoted_once_for_a_waiting_reader(client, monkeypatch):
    descriptor = _descriptor()
    sent = []
    monkeypatch.setattr(summary_projection, "_client", lambda: client)
    monkeypatch.setattr(
        ontology_summary.refresh_summary_projection,
        "send_with_options",
        lambda **kw: sent.append(kw),
    )
    assert summary_projection.queue_summary_shape_refresh(descriptor)
    assert not summary_projection.queue_summary_shape_refresh(descriptor)
    with work_priority.interactive_scope():
        assert summary_projection.queue_summary_shape_refresh(descriptor)
        assert not summary_projection.queue_summary_shape_refresh(descriptor)
    assert len(sent) == 2
    assert client.get(queue_key(descriptor["_shape_id"])).startswith(b"b:")
    assert client.get(promotion_key(descriptor["_shape_id"])).startswith(b"i:")


def test_promotion_preserves_tenant_and_branch_scope(client, monkeypatch):
    descriptor = _descriptor()
    branch_id = uuid4()
    descriptor["branch_id"] = str(branch_id)
    observed = []
    monkeypatch.setattr(summary_projection, "_client", lambda: client)
    monkeypatch.setattr(
        ontology_summary.refresh_summary_projection,
        "send_with_options",
        lambda **kw: observed.append((current_project_branch_id(), kw)),
    )
    assert summary_projection.queue_summary_shape_refresh(descriptor)
    with work_priority.interactive_scope():
        assert summary_projection.queue_summary_shape_refresh(descriptor)
    assert len(observed) == 2
    for branch, message in observed:
        assert branch == branch_id
        assert message["tenant_id"] == descriptor["tenant_id"]
        assert message["args"] == (descriptor, str(branch_id))
    assert current_project_branch_id() is None


def test_first_interactive_refresh_is_not_duplicated(client, monkeypatch):
    descriptor = _descriptor()
    sent = []
    monkeypatch.setattr(summary_projection, "_client", lambda: client)
    monkeypatch.setattr(
        ontology_summary.refresh_summary_projection,
        "send_with_options",
        lambda **kw: sent.append(kw),
    )
    with work_priority.interactive_scope():
        assert summary_projection.queue_summary_shape_refresh(descriptor)
        assert not summary_projection.queue_summary_shape_refresh(descriptor)
    assert len(sent) == 1
    assert not client.exists(promotion_key(descriptor["_shape_id"]))


def test_concurrent_readers_share_one_promotion(client, monkeypatch):
    descriptor = _descriptor()
    sent = []
    monkeypatch.setattr(summary_projection, "_client", lambda: client)
    monkeypatch.setattr(
        ontology_summary.refresh_summary_projection,
        "send_with_options",
        lambda **kw: sent.append(kw),
    )
    assert summary_projection.queue_summary_shape_refresh(descriptor)

    def promote():
        with work_priority.interactive_scope():
            return summary_projection.queue_summary_shape_refresh(descriptor)

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _index: promote(), range(16)))
    assert sum(results) == 1
    assert len(sent) == 2


def test_legacy_queued_refresh_can_be_promoted(client, monkeypatch):
    descriptor = _descriptor()
    client.set(queue_key(descriptor["_shape_id"]), "1", ex=60)
    monkeypatch.setattr(summary_projection, "_client", lambda: client)
    sent = []
    monkeypatch.setattr(
        ontology_summary.refresh_summary_projection,
        "send_with_options",
        lambda **kw: sent.append(kw),
    )
    with work_priority.interactive_scope():
        assert summary_projection.queue_summary_shape_refresh(descriptor)
    assert len(sent) == 1


def test_expired_interactive_refresh_can_be_promoted(client, monkeypatch):
    descriptor = _descriptor()
    client.set(queue_key(descriptor["_shape_id"]), f"i:{time.time() - 1}:old", ex=60)
    monkeypatch.setattr(summary_projection, "_client", lambda: client)
    sent = []
    monkeypatch.setattr(
        ontology_summary.refresh_summary_projection,
        "send_with_options",
        lambda **kw: sent.append(kw),
    )
    with work_priority.interactive_scope():
        assert summary_projection.queue_summary_shape_refresh(descriptor)
    assert len(sent) == 1


def test_failed_promotion_keeps_the_original_refresh_and_can_retry(client, monkeypatch):
    descriptor = _descriptor()
    monkeypatch.setattr(summary_projection, "_client", lambda: client)
    actor = ontology_summary.refresh_summary_projection
    monkeypatch.setattr(actor, "send_with_options", lambda **_kw: None)
    assert summary_projection.queue_summary_shape_refresh(descriptor)
    original = client.get(queue_key(descriptor["_shape_id"]))

    def fail(**_kwargs):
        raise RuntimeError("enqueue failed")

    monkeypatch.setattr(actor, "send_with_options", fail)
    with work_priority.interactive_scope():
        assert not summary_projection.queue_summary_shape_refresh(descriptor)
    assert client.get(queue_key(descriptor["_shape_id"])) == original
    assert not client.exists(promotion_key(descriptor["_shape_id"]))
    monkeypatch.setattr(actor, "send_with_options", lambda **_kw: None)
    with work_priority.interactive_scope():
        assert summary_projection.queue_summary_shape_refresh(descriptor)


def test_failed_enqueue_cannot_delete_a_newer_queue_owner(client, monkeypatch):
    descriptor = _descriptor()
    key = queue_key(descriptor["_shape_id"])
    monkeypatch.setattr(summary_projection, "_client", lambda: client)

    def replace_then_fail(**_kwargs):
        client.set(key, "new-owner", ex=60)
        raise RuntimeError("enqueue failed")

    monkeypatch.setattr(
        ontology_summary.refresh_summary_projection, "send_with_options", replace_then_fail
    )
    assert not summary_projection.queue_summary_shape_refresh(descriptor)
    assert client.get(key) == b"new-owner"


def test_finished_owner_clears_both_queue_markers(client, monkeypatch):
    descriptor = _descriptor()
    key = queue_key(descriptor["_shape_id"])
    promoted = promotion_key(descriptor["_shape_id"])
    client.set(key, "background", ex=60)
    client.set(promoted, "interactive", ex=60)
    monkeypatch.setattr(ontology_summary, "_client", lambda: client)
    monkeypatch.setattr(ontology_summary._runtime, "get_session", lambda: nullcontext(object()))
    monkeypatch.setattr(ontology_summary, "refresh_summary_shape", lambda *_a, **_k: True)
    monkeypatch.setattr(ontology_summary, "note_refresh_success", lambda *_a: None)
    ontology_summary.refresh_summary_projection.fn(descriptor, None)
    assert not client.exists(key, promoted)


def test_forgetting_a_shape_clears_its_promotion(client, monkeypatch):
    shape_id = uuid4().hex
    client.set(promotion_key(shape_id), "interactive", ex=60)
    monkeypatch.setattr(summary_projection, "_client", lambda: client)
    assert summary_projection._forget_shape_id(shape_id, descriptor={})
    assert not client.exists(promotion_key(shape_id))


def test_promoted_summary_runs_before_its_background_delivery(client, monkeypatch):
    broker = RedisBroker(
        client=client,
        namespace=uuid4().hex,
        middleware=[
            Retries(max_retries=0),
            TenantContextMiddleware(),
            WorkPriorityMiddleware(),
            FairShareMiddleware(),
        ],
    )
    executed = []

    def refresh(descriptor, _branch):
        executed.append(
            (descriptor["_shape_id"], work_priority.current_interactive_until() is not None)
        )

    actor = dramatiq.actor(
        refresh, actor_name="summary_test", queue_name="ontology_summary", broker=broker
    )
    monkeypatch.setattr(summary_projection, "_client", lambda: client)
    monkeypatch.setattr(
        ontology_summary.refresh_summary_projection, "send_with_options", actor.send_with_options
    )
    other, target = _descriptor(), _descriptor()
    other["tenant_id"] = target["tenant_id"]
    assert summary_projection.queue_summary_shape_refresh(other)
    assert summary_projection.queue_summary_shape_refresh(target)
    with work_priority.interactive_scope():
        assert summary_projection.queue_summary_shape_refresh(target)
    assert (
        process_job(
            broker,
            queues=("ontology_summary",),
            interrupted=threading.Event(),
            threads=1,
            idle_seconds=1,
            max_deliveries=10,
        )
        == 0
    )
    assert executed[0] == (target["_shape_id"], True)
    assert sorted(shape for shape, _ in executed) == sorted(
        [other["_shape_id"], target["_shape_id"], target["_shape_id"]]
    )
