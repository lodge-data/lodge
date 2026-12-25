"""Cached cohort reads keep their backing summary shape active."""

import time
from uuid import uuid4

import redis

from backend.modules.ontology.timeseries import summary_read_activity as activity
from backend.modules.ontology.timeseries.summary_subset_index import LAST_READ_INDEX
from backend.tests.support.worker_job_helpers import client as client


def test_cached_response_touches_its_shape_and_mirrors_render_identity(client, monkeypatch):
    monkeypatch.setattr(activity, "cache_client", lambda: client)
    shape = uuid4().hex
    client.zadd(LAST_READ_INDEX, {shape: time.time() - 90_000})
    with activity.record_response_shapes(["cohort", "render"]):
        activity.note_shape(shape)
    assert activity.touch_cached_shape("render", mirror_identity="other-as-of") is True
    assert client.zscore(LAST_READ_INDEX, shape) > time.time() - 5
    assert activity.touch_cached_shape("cohort") is True
    assert activity.touch_cached_shape("other-as-of") is True
    client.zrem(LAST_READ_INDEX, shape)
    assert activity.touch_cached_shape("render") is False


def test_missing_and_unassociated_entries_fail_safe(client, monkeypatch):
    monkeypatch.setattr(activity, "cache_client", lambda: client)
    assert activity.touch_cached_shape("old-entry") is False
    with activity.record_response_shapes(["unassociated"]):
        pass
    assert activity.touch_cached_shape("unassociated") is True
    assert client.keys(LAST_READ_INDEX) == []


def test_failed_computation_does_not_associate_a_response(client, monkeypatch):
    monkeypatch.setattr(activity, "cache_client", lambda: client)
    try:
        with activity.record_response_shapes(["failed"]):
            activity.note_shape(uuid4().hex)
            raise ValueError("failed")
    except ValueError:
        pass
    assert activity.touch_cached_shape("failed") is False


def test_unavailable_activity_cache_does_not_refuse_a_cached_response(monkeypatch):
    class Down:
        def eval(self, *_args):
            raise redis.ConnectionError("temporary")

    monkeypatch.setattr(activity, "cache_client", lambda: Down())
    assert activity.touch_cached_shape("cached") is None


def test_associations_are_bounded_and_only_derived_keys_are_evicted(client, monkeypatch):
    monkeypatch.setattr(activity, "cache_client", lambda: client)
    monkeypatch.setattr(activity, "_MAX_ASSOCIATIONS", 2)
    client.set("unrelated-broker-key", "keep")
    for identity in ("first", "second", "third"):
        with activity.record_response_shapes([identity]):
            pass
        time.sleep(0.001)
    assert client.zcard(activity._INDEX) == 2
    assert activity.touch_cached_shape("first") is False
    assert activity.touch_cached_shape("second") is True
    assert activity.touch_cached_shape("third") is True
    assert client.get("unrelated-broker-key") == b"keep"


def test_touching_one_cached_identity_does_not_warm_another_shape(client, monkeypatch):
    monkeypatch.setattr(activity, "cache_client", lambda: client)
    first, second = uuid4().hex, uuid4().hex
    client.zadd(LAST_READ_INDEX, {first: 1, second: 1})
    with activity.record_response_shapes(["tenant-one-response"]):
        activity.note_shape(first)
    with activity.record_response_shapes(["tenant-two-response"]):
        activity.note_shape(second)
    assert activity.touch_cached_shape("tenant-one-response") is True
    assert client.zscore(LAST_READ_INDEX, first) > 1
    assert client.zscore(LAST_READ_INDEX, second) == 1
