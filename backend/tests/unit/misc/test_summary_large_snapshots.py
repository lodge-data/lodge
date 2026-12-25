"""Large projections must retain complete durable data beyond Redis limits."""

from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy.exc import SQLAlchemyError

from backend.core.project_branches.namespace import branch_mutable_key
from backend.modules.ontology.timeseries import summary_projection, summary_redis_budget
from backend.modules.ontology.timeseries import summary_projection_cache as cache
from backend.modules.ontology.timeseries import summary_snapshot_store as snapshots
from backend.modules.ontology.timeseries.summary import HistorySummaryRequest
from backend.modules.ontology.timeseries.summary_result_cache import SummaryCacheContext
from backend.tests.support.worker_job_helpers import client as client


@pytest.fixture
def serving(monkeypatch, client):
    redis = client
    redis.set(summary_redis_budget._USED_KEY, 0, ex=900)
    table = {}
    monkeypatch.setattr(cache, "_client", lambda: redis)

    def publish(
        _session, *, shape_id, revision, cache_prefix, index_payload, summaries_payload, **_
    ):
        table[shape_id] = SimpleNamespace(
            revision=revision,
            cache_prefix=cache_prefix,
            index=index_payload,
            summaries=summaries_payload,
        )

    def load(_session, shape_id, payload):
        row = table.get(shape_id)
        value = getattr(row, payload, None)
        return (
            snapshots.StoredSnapshot(row.revision, row.cache_prefix, value)
            if value is not None
            else None
        )

    monkeypatch.setattr(snapshots, "publish", publish)
    monkeypatch.setattr(snapshots, "load", load)
    monkeypatch.setattr(
        snapshots,
        "revision_of",
        lambda _session, shape_id: (
            table[shape_id].revision
            if shape_id in table
            and table[shape_id].index is not None
            and table[shape_id].summaries is not None
            else None
        ),
    )
    return redis, table


def _context(revision):
    return SummaryCacheContext(
        f"ontology:timeseries-summary:v12:t:p:{revision}:shape",
        stable_prefix="ontology:timeseries-summary:v12:t:p:shape:shape",
        revision=revision,
        project_id=uuid4(),
    )


def _request():
    return HistorySummaryRequest(
        start=datetime(2020, 1, 1, tzinfo=UTC),
        end=datetime(2020, 12, 31, tzinfo=UTC),
        anchor_property="role",
        projection={"measures": ["entity_count"]},
    )


def _offline(*args, **kwargs):
    raise SQLAlchemyError("offline")


def test_oversized_payloads_are_durable_and_new_revision_beats_stale_redis(serving, monkeypatch):
    redis, table = serving
    first = _context("r1")
    second = SummaryCacheContext(
        first.prefix.replace(":r1:", ":r2:"),
        stable_prefix=first.stable_prefix,
        revision="r2",
        project_id=first.project_id,
    )
    session = SimpleNamespace(rollback=lambda: None, commit=lambda: None)
    old_id, new_id = uuid4(), uuid4()
    old = {old_id: [{"group": {}, "values": {"games": {"count": 1}}}]}
    new = {new_id: [{"group": {}, "values": {"games": {"count": 2}}}]}
    cache.write_cached_cohort_summaries(first, old, request=_request(), session=session)
    monkeypatch.setattr(cache, "_MAX_INDEX_CACHE_BYTES", 1)
    monkeypatch.setattr(cache, "_MAX_COHORT_CACHE_BYTES", 1)
    cache.write_cached_cohort_summaries(second, new, request=_request(), session=session)

    index = cache.read_cached_cohort_index(second, session=session)
    result = cache.read_cached_cohort_projection(second, session=session)
    assert index is not None and index.fresh and set(index.index["owners"]) == {str(new_id)}
    assert result is not None and result.fresh and result.summaries == new
    assert len(table) == 1
    assert not redis.exists(branch_mutable_key(second.prefix, "cohort-index"))
    assert not redis.exists(branch_mutable_key(second.prefix, "cohort-summaries"))
    assert (
        redis.get(branch_mutable_key(first.stable_prefix, "latest-cohort-summaries"))
        == second.prefix.encode()
    )
    unavailable = SummaryCacheContext(
        first.prefix.replace(":r1:", ":unavailable:"),
        stable_prefix=first.stable_prefix,
        revision=None,
        read_only=True,
        project_id=first.project_id,
    )
    last_complete = cache.read_cached_cohort_projection(unavailable, session=session)
    assert last_complete is not None and not last_complete.fresh and last_complete.summaries == new


def test_failed_durable_write_does_not_forget_the_previous_projection(serving, monkeypatch):
    redis, _ = serving
    first = _context("r1")
    second = SummaryCacheContext(
        first.prefix.replace(":r1:", ":r2:"),
        stable_prefix=first.stable_prefix,
        revision="r2",
        project_id=first.project_id,
    )
    session = SimpleNamespace(rollback=lambda: None, commit=lambda: None)
    old = {uuid4(): [{"group": {}, "values": {"games": {"count": 1}}}]}
    cache.write_cached_cohort_summaries(first, old, request=_request(), session=session)
    monkeypatch.setattr(cache, "_MAX_INDEX_CACHE_BYTES", 1)
    monkeypatch.setattr(cache, "_MAX_COHORT_CACHE_BYTES", 1)
    monkeypatch.setattr(snapshots, "publish", _offline)
    cache.write_cached_cohort_summaries(second, old, request=_request(), session=session)

    result = cache.read_cached_cohort_projection(second, session=session)
    assert result is not None and not result.fresh and result.summaries == old
    assert (
        redis.get(branch_mutable_key(first.stable_prefix, "latest-cohort-summaries"))
        == first.prefix.encode()
    )


def test_newer_stale_redis_wins_when_durable_publication_failed(serving, monkeypatch):
    redis, _ = serving
    first = _context("r1")
    second = SummaryCacheContext(
        first.prefix.replace(":r1:", ":r2:"),
        stable_prefix=first.stable_prefix,
        revision="r2",
        project_id=first.project_id,
    )
    third = SummaryCacheContext(
        first.prefix.replace(":r1:", ":r3:"),
        stable_prefix=first.stable_prefix,
        revision="r3",
        project_id=first.project_id,
    )
    session = SimpleNamespace(rollback=lambda: None, commit=lambda: None)
    old = {uuid4(): [{"group": {}, "values": {"games": {"count": 1}}}]}
    newer = {uuid4(): [{"group": {}, "values": {"games": {"count": 2}}}]}
    cache.write_cached_cohort_summaries(first, old, request=_request(), session=session)
    monkeypatch.setattr(snapshots, "publish", _offline)
    cache.write_cached_cohort_summaries(second, newer, request=_request(), session=session)

    result = cache.read_cached_cohort_projection(third, session=session)
    assert result is not None and not result.fresh and result.summaries == newer
    assert (
        redis.get(branch_mutable_key(first.stable_prefix, "latest-cohort-summaries"))
        == second.prefix.encode()
    )


def test_refresh_releases_only_its_own_lock_token(monkeypatch, client) -> None:
    monkeypatch.setattr(summary_projection, "index_shape", lambda *args, **kwargs: None)
    monkeypatch.setattr(summary_projection, "publish_slices", lambda *args, **kwargs: None)
    context = SummaryCacheContext("current", stable_prefix="stable", revision="r1")
    monkeypatch.setattr(summary_projection, "_client", lambda: client)
    monkeypatch.setattr(summary_projection, "summary_cache_context", lambda *_a, **_k: context)
    monkeypatch.setattr(summary_projection, "read_cached_cohort_index", lambda _context, **_k: None)
    monkeypatch.setattr(
        summary_projection, "read_cached_cohort_projection", lambda _context, **_k: None
    )
    monkeypatch.setattr(summary_projection, "discover_cached_cohort_sources", lambda *_a, **_k: [])

    def successor_takes_lock(*_args, **_kwargs):
        client.set(summary_projection._refresh_lock_key(context), "successor", ex=90)
        return {}

    monkeypatch.setattr(summary_projection, "summarize_cached_cohort", successor_takes_lock)
    monkeypatch.setattr(summary_projection, "write_cached_cohort_summaries", lambda *_a, **_k: True)
    monkeypatch.setattr(summary_projection, "record_verified", lambda *_a, **_k: None)
    descriptor = {
        "tenant_id": None,
        "project_id": str(uuid4()),
        "branch_id": None,
        "property_names": ["role"],
        "request": _request().model_dump(mode="json"),
        "group_filters": {},
        "shape_dimensions": {"cohort_entity_type": "person"},
    }

    assert not summary_projection.refresh_summary_shape(
        SimpleNamespace(commit=lambda: None), descriptor
    )
    assert client.get(summary_projection._refresh_lock_key(context)) == b"successor"


def test_worker_does_not_mark_a_failed_snapshot_as_current(monkeypatch):
    context = SummaryCacheContext("current", stable_prefix="stable", revision="r1")
    monkeypatch.setattr(
        summary_projection,
        "_client",
        lambda: SimpleNamespace(
            set=lambda *_args, **_kwargs: True,
            eval=lambda *_args: 1,
        ),
    )
    monkeypatch.setattr(summary_projection, "index_shape", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        summary_projection, "summary_cache_context", lambda *_args, **_kwargs: context
    )
    monkeypatch.setattr(
        summary_projection, "read_cached_cohort_index", lambda *_args, **_kwargs: None
    )
    monkeypatch.setattr(
        summary_projection, "read_cached_cohort_projection", lambda *_args, **_kwargs: None
    )
    monkeypatch.setattr(
        summary_projection, "discover_cached_cohort_sources", lambda *_args, **_kwargs: []
    )
    monkeypatch.setattr(summary_projection, "summarize_cached_cohort", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(
        summary_projection, "write_cached_cohort_summaries", lambda *_args, **_kwargs: False
    )
    monkeypatch.setattr(
        summary_projection,
        "record_verified",
        lambda *_args, **_kwargs: pytest.fail("failed snapshot marked current"),
    )
    monkeypatch.setattr(
        summary_projection,
        "publish_slices",
        lambda *_args, **_kwargs: pytest.fail("failed snapshot published slices"),
    )
    descriptor = {
        "tenant_id": None,
        "project_id": str(uuid4()),
        "branch_id": None,
        "property_names": ["role"],
        "request": _request().model_dump(mode="json"),
        "group_filters": {},
        "shape_dimensions": {"cohort_entity_type": "person"},
    }
    with pytest.raises(RuntimeError, match="snapshot could not be published"):
        summary_projection.refresh_summary_shape(SimpleNamespace(commit=lambda: None), descriptor)


def test_hot_partial_legacy_snapshot_is_rebuilt_before_it_is_verified(serving, monkeypatch):
    redis, table = serving
    context = _context("r1")
    session = SimpleNamespace(rollback=lambda: None, commit=lambda: None)
    owner = uuid4()
    old = {owner: [{"group": {}, "values": {"games": {"count": 1}}}]}
    new = {owner: [{"group": {}, "values": {"games": {"count": 2}}}]}
    cache.write_cached_cohort_summaries(context, old, request=_request(), session=session)
    next(iter(table.values())).summaries = None
    redis.delete(branch_mutable_key(context.prefix, "cohort-summaries"))
    monkeypatch.setattr(summary_projection, "_client", lambda: redis)
    monkeypatch.setattr(summary_projection, "index_shape", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(summary_projection, "publish_slices", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        summary_projection, "summary_cache_context", lambda *_args, **_kwargs: context
    )
    monkeypatch.setattr(
        summary_projection, "discover_cached_cohort_sources", lambda *_args, **_kwargs: []
    )
    monkeypatch.setattr(
        summary_projection, "summarize_cached_cohort", lambda *_args, **_kwargs: new
    )
    verified = []
    monkeypatch.setattr(
        summary_projection, "record_verified", lambda *_args, **_kwargs: verified.append(True)
    )
    monkeypatch.setattr(redis, "eval", lambda *_args: 1)
    descriptor = {
        "tenant_id": None,
        "project_id": str(context.project_id),
        "branch_id": None,
        "property_names": ["role"],
        "request": _request().model_dump(mode="json"),
        "group_filters": {},
        "shape_dimensions": {"cohort_entity_type": "person"},
    }

    assert summary_projection.refresh_summary_shape(session, descriptor) is True
    row = next(iter(table.values()))
    assert row.index is not None and row.summaries is not None
    assert cache.read_cached_cohort_projection(context, session=session).summaries == new
    assert verified == [True]
