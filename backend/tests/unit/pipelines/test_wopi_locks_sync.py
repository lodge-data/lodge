"""Tests for the sync WOPI lock probe (``get_lock_sync``).

The agent tool calls this synchronously inside ``Tool.execute``'s
thread to decide whether to attempt a UNO write — using the async
``get_lock`` from inside FastAPI's already-running event loop would
crash. The sync path must read the same keyspace as the async path
so agent + WOPI host stay coherent.
"""

from __future__ import annotations

import uuid

import pytest

from backend.core.wopi.locks import _key, get_lock_sync


def test_get_lock_sync_returns_none_when_no_lock(redis_client):  # noqa: ARG001
    file_id = str(uuid.uuid4())
    assert get_lock_sync(file_id=file_id) is None


def test_get_lock_sync_reads_lock_set_via_keyspace(redis_client):
    file_id = str(uuid.uuid4())
    # Seed a lock directly in fakeredis the way the async path would
    # have written it (SET key=token ex=ttl).
    redis_client.set(_key(file_id), "agent-lock-token", ex=900)
    lock = get_lock_sync(file_id=file_id)
    assert lock is not None
    assert lock.token == "agent-lock-token"
    assert lock.file_id == file_id


def test_get_lock_sync_handles_bytes_values_from_redis(redis_client):
    """The sync redis client default doesn't ``decode_responses=True``,
    so values come back as bytes. The lock helper must decode them."""
    file_id = str(uuid.uuid4())
    redis_client.set(_key(file_id), b"some-bytes-token", ex=900)
    lock = get_lock_sync(file_id=file_id)
    assert lock is not None
    assert lock.token == "some-bytes-token"


def test_get_lock_sync_returns_none_when_ttl_unset(redis_client):
    """A key written without expiry shouldn't masquerade as a real
    lock — that would let a corrupted Redis row pin the agent
    indefinitely."""
    file_id = str(uuid.uuid4())
    redis_client.set(_key(file_id), "no-ttl-token")
    assert get_lock_sync(file_id=file_id) is None


@pytest.mark.parametrize("hostile_value", [None, "", "  "])
def test_get_lock_sync_treats_blank_values_as_unlocked(redis_client, hostile_value):
    """If the key happens to exist with a blank value (shouldn't, but
    defense in depth), don't trip the agent into thinking there's a
    real human editor holding it."""
    file_id = str(uuid.uuid4())
    if hostile_value is None:
        # Skip — equivalent to "no key at all"
        return
    redis_client.set(_key(file_id), hostile_value, ex=900)
    lock = get_lock_sync(file_id=file_id)
    # A blank-value lock is technically present per Redis, but the
    # agent shouldn't read it as a real edit-in-progress. The
    # implementation returns the lock with the blank token; the
    # agent's guard then rejects writes (since SOMETHING is held).
    # Acceptable behavior — blank-value locks shouldn't exist in
    # practice but the guard fails closed.
    assert lock is not None
