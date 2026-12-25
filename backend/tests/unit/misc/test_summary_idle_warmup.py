"""Idle background views do not block current summary requests."""

import time
from contextlib import nullcontext
from uuid import uuid4

import redis

from backend.core.jobs import work_priority
from backend.modules.ontology.timeseries import summary_refresh_state
from backend.modules.ontology.timeseries.summary_refresh_queue import promotion_key, queue_key
from backend.modules.ontology.timeseries.summary_subset_index import (
    LAST_READ_INDEX,
    REGISTRY_PREFIX,
)
from backend.tests.support.worker_job_helpers import client as client
from backend.workers import ontology_summary as worker


def _descriptor():
    return {"_shape_id": uuid4().hex, "tenant_id": str(uuid4()), "branch_id": None}


def _prepare(client, descriptor, *, age, marker="b:queued"):
    shape = descriptor["_shape_id"]
    client.set(queue_key(shape), marker, ex=300)
    if age is not None:
        client.zadd(LAST_READ_INDEX, {shape: time.time() - age})


def _actor(monkeypatch, client, descriptor, action):
    monkeypatch.setattr(worker, "_client", lambda: client)
    monkeypatch.setattr(worker._runtime, "get_session", lambda: nullcontext(object()))
    monkeypatch.setattr(worker, "refresh_summary_shape", action)
    monkeypatch.setattr(worker, "note_refresh_success", lambda *_: None)
    worker.refresh_summary_projection.fn(descriptor, None)


def test_scheduler_skips_idle_shapes_but_keeps_them_registered(client, monkeypatch):
    old, recent, unknown = (_descriptor() for _ in range(3))
    now = time.time()
    ids = [d["_shape_id"] for d in (old, recent, unknown)]
    client.zadd(f"{REGISTRY_PREFIX}:index", {shape: now - 100 for shape in ids})
    client.zadd(LAST_READ_INDEX, {ids[0]: now - 86_401, ids[1]: now - 30})
    monkeypatch.setattr(summary_refresh_state, "_current_revision", lambda *_: None)

    due = summary_refresh_state.due_shapes(object(), client, [old, recent, unknown])

    assert due == [recent, unknown]
    assert client.zscore(f"{REGISTRY_PREFIX}:index", ids[0]) >= now
    assert client.zscore(LAST_READ_INDEX, ids[0]) is not None


def test_idle_delivery_releases_markers_without_computing(client, monkeypatch):
    descriptor = _descriptor()
    _prepare(client, descriptor, age=86_401)
    called = []
    _actor(monkeypatch, client, descriptor, lambda *_a, **_k: called.append(True))
    assert called == []
    assert not client.exists(queue_key(descriptor["_shape_id"]))
    assert not client.exists(queue_key(descriptor["_shape_id"]) + ":owner")
    assert client.zscore(LAST_READ_INDEX, descriptor["_shape_id"]) is not None


def test_read_arriving_before_idle_check_keeps_delivery(client, monkeypatch):
    descriptor = _descriptor()
    _prepare(client, descriptor, age=86_401)
    original = client.eval

    def read_before_check(script, *args):
        if script == worker._RELEASE_IDLE:
            client.zadd(LAST_READ_INDEX, {descriptor["_shape_id"]: time.time()})
        return original(script, *args)

    monkeypatch.setattr(client, "eval", read_before_check)
    called = []
    _actor(monkeypatch, client, descriptor, lambda *_a, **_k: called.append(True))
    assert called == [True]


def test_read_arriving_after_idle_check_can_enqueue(client, monkeypatch):
    from backend.modules.ontology.timeseries import summary_projection

    descriptor = _descriptor()
    _prepare(client, descriptor, age=86_401)
    monkeypatch.setattr(summary_projection, "_client", lambda: client)
    sent = []
    monkeypatch.setattr(
        worker.refresh_summary_projection, "send_with_options", lambda **kw: sent.append(kw)
    )
    original = client.eval

    def read_after_check(script, *args):
        result = original(script, *args)
        if script == worker._RELEASE_IDLE and result == 1:
            client.zadd(LAST_READ_INDEX, {descriptor["_shape_id"]: time.time()})
            assert summary_projection.queue_summary_shape_refresh(descriptor)
        return result

    monkeypatch.setattr(client, "eval", read_after_check)
    called = []
    _actor(monkeypatch, client, descriptor, lambda *_a, **_k: called.append(True))
    assert called == []
    assert len(sent) == 1
    assert client.exists(queue_key(descriptor["_shape_id"]))


def test_recent_unknown_interactive_and_promoted_deliveries_are_not_skipped(client, monkeypatch):
    for age, marker, promoted, interactive in [
        (1, "b:queued", False, False),
        (None, "b:queued", False, False),
        (86_401, "i:1:queued", False, False),
        (86_401, "b:queued", True, False),
        (86_401, "b:queued", False, True),
    ]:
        descriptor = _descriptor()
        _prepare(client, descriptor, age=age, marker=marker)
        if promoted:
            client.set(promotion_key(descriptor["_shape_id"]), "promotion", ex=60)
        called = []
        with work_priority.interactive_scope() if interactive else nullcontext():
            _actor(monkeypatch, client, descriptor, lambda *_a, **_k: called.append(True))
        assert called == [True]


def test_activity_redis_failure_keeps_delivery(client, monkeypatch):
    descriptor = _descriptor()
    _prepare(client, descriptor, age=86_401)
    original = client.eval

    def unavailable(script, *args):
        if script == worker._RELEASE_IDLE:
            raise redis.ConnectionError("temporary")
        return original(script, *args)

    monkeypatch.setattr(client, "eval", unavailable)
    called = []
    _actor(monkeypatch, client, descriptor, lambda *_a, **_k: called.append(True))
    assert called == [True]
