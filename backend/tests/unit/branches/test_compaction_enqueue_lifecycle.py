"""Compaction retries cannot release another delivery's admission token."""

import uuid

import pytest

from backend.core.tables.transactions.compaction import release_compaction_enqueue
from backend.workers.ingest import compact_datatable_actor


@pytest.mark.parametrize("token", [None, "previous-delivery"])
def test_old_or_unstamped_delivery_preserves_successor_claim(redis_client, token) -> None:
    table_id = str(uuid.uuid4())
    key = f"lodge:compaction-enqueued:{table_id}"
    redis_client.set(key, "successor", ex=300)
    release_compaction_enqueue(table_id, token)
    assert redis_client.get(key) == b"successor"


def test_failed_compaction_keeps_claim_for_retry(monkeypatch, redis_client) -> None:
    table_id = str(uuid.uuid4())
    key = f"lodge:compaction-enqueued:{table_id}"
    redis_client.set(key, "delivery", ex=300)

    def fail(*_args, **_kwargs):
        raise RuntimeError("interrupted rewrite")

    monkeypatch.setattr("backend.workers.tables.compaction.run_datatable_compaction", fail)
    with pytest.raises(RuntimeError, match="interrupted rewrite"):
        compact_datatable_actor.fn(table_id, enqueue_token="delivery")
    assert redis_client.get(key) == b"delivery"


def test_replacement_between_watch_and_delete_is_preserved(monkeypatch, redis_client) -> None:
    table_id = str(uuid.uuid4())
    key = f"lodge:compaction-enqueued:{table_id}"
    redis_client.set(key, "delivery", ex=300)
    pipeline = redis_client.pipeline

    def racing_pipeline(*args, **kwargs):
        pipe = pipeline(*args, **kwargs)
        execute = pipe.execute

        def replace_then_execute(*args, **kwargs):
            redis_client.set(key, "successor", ex=300)
            return execute(*args, **kwargs)

        monkeypatch.setattr(pipe, "execute", replace_then_execute)
        return pipe

    monkeypatch.setattr(redis_client, "pipeline", racing_pipeline)
    release_compaction_enqueue(table_id, "delivery")
    assert redis_client.get(key) == b"successor"


def test_redis_failure_does_not_fail_completed_compaction(monkeypatch, caplog) -> None:
    def unavailable():
        raise ConnectionError("Redis unavailable")

    monkeypatch.setattr("backend.core.clients.redis.get_redis", unavailable)
    release_compaction_enqueue(str(uuid.uuid4()), "delivery")
    assert "its claim will expire" in caplog.text
