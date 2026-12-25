"""A deferred sync may extend only its own connector lock."""

import uuid

from backend.core.connectors.jobs import dispatch


def test_capacity_wait_renews_only_the_recorded_owner(monkeypatch, redis_client):
    monkeypatch.setattr(dispatch, "get_redis", lambda: redis_client)
    connector_id, job_id, other_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    key = dispatch.connector_lock_key(connector_id)
    redis_client.set(key, str(job_id), ex=10)
    assert dispatch.renew_owned_dispatch_lock(connector_id, job_id)
    assert redis_client.ttl(key) > 10
    assert not dispatch.renew_owned_dispatch_lock(connector_id, other_id)
    assert redis_client.get(key).decode() == str(job_id)
    redis_client.delete(key)
    assert not dispatch.renew_owned_dispatch_lock(connector_id, job_id)
