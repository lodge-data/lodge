"""Expired descriptors must not occupy every bounded scheduler batch."""

import json
from unittest.mock import MagicMock
from uuid import uuid4

import redis

from backend.modules.ontology.timeseries import summary_projection as registry
from backend.tests.support.worker_job_helpers import client as client


def test_missing_descriptors_do_not_strand_later_live_shapes(client, monkeypatch):
    monkeypatch.setattr(registry, "_client", lambda: client)
    ghosts = [uuid4().hex for _ in range(257)]
    live = uuid4().hex
    client.zadd(registry._REGISTRY_INDEX, {shape: index for index, shape in enumerate(ghosts)})
    client.zadd(registry._LAST_READ_INDEX, {shape: index for index, shape in enumerate(ghosts)})
    client.zadd(registry._REGISTRY_INDEX, {live: 1000})
    client.zadd(registry._LAST_READ_INDEX, {live: 1000})
    client.set(registry._descriptor_key(live), json.dumps({"_shape_id": live}))

    assert registry.registered_summary_shapes(limit=256) == []
    assert registry.registered_summary_shapes(limit=256) == [{"_shape_id": live}]
    assert client.zrange(registry._REGISTRY_INDEX, 0, -1) == [live.encode()]
    assert client.zrange(registry._LAST_READ_INDEX, 0, -1) == [live.encode()]


def test_cleanup_does_not_remove_a_concurrently_registered_descriptor(client, monkeypatch):
    monkeypatch.setattr(registry, "_client", lambda: client)
    shape = uuid4().hex
    client.zadd(registry._REGISTRY_INDEX, {shape: 0})
    client.zadd(registry._LAST_READ_INDEX, {shape: 0})
    original_mget = client.mget

    def register_after_read(keys):
        values = original_mget(keys)
        client.set(registry._descriptor_key(shape), json.dumps({"_shape_id": shape}))
        return values

    monkeypatch.setattr(client, "mget", register_after_read)
    assert registry.registered_summary_shapes() == []
    assert client.zscore(registry._REGISTRY_INDEX, shape) is not None
    assert client.zscore(registry._LAST_READ_INDEX, shape) is not None
    assert registry.registered_summary_shapes() == [{"_shape_id": shape}]


def test_cleanup_failure_does_not_hide_valid_descriptors(client, monkeypatch):
    monkeypatch.setattr(registry, "_client", lambda: client)
    ghost, live = uuid4().hex, uuid4().hex
    client.zadd(registry._REGISTRY_INDEX, {ghost: 0, live: 1})
    client.set(registry._descriptor_key(live), json.dumps({"_shape_id": live}))
    pipeline = MagicMock()
    pipeline.execute.side_effect = redis.ConnectionError("unavailable")
    monkeypatch.setattr(client, "pipeline", lambda **_kwargs: pipeline)

    assert registry.registered_summary_shapes() == [{"_shape_id": live}]
