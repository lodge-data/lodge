from dataclasses import replace
from datetime import datetime, timezone
from uuid import uuid4

import pytest

from backend.api.ontology import page_distributed_flight, read_cache_refresh
from backend.api.ontology.entity_page_compute import PageQuery
from backend.modules.ontology.read_cache import store
from backend.workers.read_cache_refresh import TIME_LIMIT_MS


def test_related_replay_preserves_filters_and_time_bounds():
    now = datetime(2025, 1, 2, 3, 4, tzinfo=timezone.utc)
    query = PageQuery(
        entity_type="person",
        view="summary",
        projected=(),
        requested_limit=50,
        effective_limit=50,
        relationship_type="coaches_team",
        relationship_direction="incoming",
        related_entity_type="team",
        related_prop=("gender:eq:FEMALE",),
        valid_at=now,
        valid_from=now,
        valid_to=now,
    )
    assert query.related_replayable
    assert PageQuery.from_replay(query.replay()) == query
    for unsafe in (
        replace(query, source_document_id=uuid4()),
        replace(query, selection_entity_ids=(uuid4(),)),
        replace(query, search="coach"),
        replace(query, snapshot_as_of=now),
        replace(query, relationship_limit=1),
        replace(query, view="full"),
    ):
        assert not unsafe.related_replayable


def test_refresh_slots_are_bounded_and_outlive_the_worker_time_limit(monkeypatch):
    monkeypatch.setattr(read_cache_refresh.settings, "read_cache_related_refresh_concurrency", 2)
    lease = read_cache_refresh._related_refresh_lease()
    assert lease is not None and lease.token is not None
    other = read_cache_refresh._related_refresh_lease()
    assert other is not None and other.token is not None and other.key != lease.key
    try:
        assert store.write_client().ttl(lease.key) >= TIME_LIMIT_MS // 1000
        assert read_cache_refresh._related_refresh_lease() is None
    finally:
        page_distributed_flight.release(lease)
        page_distributed_flight.release(other)


def test_refresh_releases_its_slot_on_failure(monkeypatch):
    def fail(*_args, **_kwargs):
        raise RuntimeError("refresh failed")

    monkeypatch.setattr(read_cache_refresh, "_refresh_one", fail)
    query = PageQuery(
        entity_type="person",
        view="summary",
        projected=(),
        requested_limit=50,
        effective_limit=50,
        relationship_type="coaches_team",
    )
    with pytest.raises(RuntimeError, match="refresh failed"):
        read_cache_refresh.refresh_one(None, {"request": query.replay()})  # type: ignore[arg-type]
    lease = read_cache_refresh._related_refresh_lease()
    assert lease is not None and lease.token is not None
    page_distributed_flight.release(lease)
