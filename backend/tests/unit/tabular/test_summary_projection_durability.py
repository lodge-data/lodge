"""Cohort summary serving state: Postgres is durable, Redis is a bounded hot copy.

Oct 9 2026: serving entries expired in Redis, so a public app read a cold cache and
failed with "Summary projection is warming". The durable copy now lives in a
Postgres snapshot; Redis entries all carry a TTL and a global byte budget keeps the
summary cache from ever filling the shared, noeviction Redis. These tests pin that
contract and the registry-owned lifecycle, against an in-memory snapshot store (the
real table is exercised in backend/tests/integration/misc/test_summary_snapshot_store.py).
"""

from __future__ import annotations

import asyncio
import threading
import time
import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
import redis

from backend.config import settings
from backend.core.ontology.branch_scope import BranchScopeViolation, selected_branch_scope
from backend.core.project_branches.namespace import branch_mutable_key
from backend.modules.ontology.timeseries import (
    summary_projection,
    summary_projection_cache,
    summary_projection_wait,
    summary_redis_budget,
    summary_result_cache,
    summary_snapshot_store,
)
from backend.modules.ontology.timeseries.summary import HistorySummaryRequest
from backend.modules.ontology.timeseries.summary_result_cache import SummaryCacheContext
from backend.modules.ontology.timeseries.summary_subset_index import (
    ShapeDescription,
    find_supersets,
)
from backend.tests.support.worker_job_helpers import client as client

STABLE = "ontology:timeseries-summary:v12:t:p:shape:abc"
POINTER = "latest-cohort-summaries"
PROJECT = uuid.uuid4()
OOM = redis.exceptions.ResponseError("OOM command not allowed when used memory > 'maxmemory'.")


@pytest.fixture(autouse=True)
def _without_slicing(monkeypatch) -> None:
    """The in-memory session here has no tables; slicing is tested against the real one."""
    monkeypatch.setattr(summary_projection, "ensure_slices", lambda *args, **kwargs: None)
    monkeypatch.setattr(summary_projection, "publish_slices", lambda *args, **kwargs: None)


class _Session:
    def __init__(self) -> None:
        self.rollbacks = 0

    def rollback(self) -> None:
        self.rollbacks += 1

    def commit(self) -> None:
        pass


@pytest.fixture
def session() -> _Session:
    return _Session()


@pytest.fixture
def rows(monkeypatch) -> dict:
    """An in-memory snapshot table keyed by shape id."""
    table: dict[str, SimpleNamespace] = {}

    def publish(
        _s,
        *,
        shape_id,
        project_id,
        tenant_id,
        revision,
        cache_prefix,
        index_payload,
        summaries_payload,
    ):
        table[shape_id] = SimpleNamespace(
            revision=revision,
            cache_prefix=cache_prefix,
            index_payload=index_payload,
            summaries_payload=summaries_payload,
            updated_at=time.time(),
        )

    def load(_s, shape_id, payload):
        row = table.get(shape_id)
        value = (
            None
            if row is None
            else getattr(row, f"{'index' if payload == 'index' else 'summaries'}_payload")
        )
        if value is None:
            return None
        return summary_snapshot_store.StoredSnapshot(row.revision, row.cache_prefix, value)

    monkeypatch.setattr(summary_snapshot_store, "publish", publish)
    monkeypatch.setattr(summary_snapshot_store, "load", load)
    monkeypatch.setattr(
        summary_snapshot_store,
        "revision_of",
        lambda _s, sid: table[sid].revision if sid in table else None,
    )
    monkeypatch.setattr(
        summary_snapshot_store, "delete_shape", lambda _s, sid: table.pop(sid, None)
    )

    def delete_orphans(_s, registered, idle_days):
        cutoff = time.time() - idle_days * 86_400
        doomed = [k for k, v in table.items() if v.updated_at < cutoff and k not in registered]
        for key in doomed:
            del table[key]
        return len(doomed)

    monkeypatch.setattr(summary_snapshot_store, "delete_orphans", delete_orphans)
    return table


@pytest.fixture
def redis_client(monkeypatch, rows, client):
    client.set(summary_redis_budget._USED_KEY, 0, ex=900)
    monkeypatch.setattr(summary_result_cache, "_client", lambda: client)
    monkeypatch.setattr(summary_projection_cache, "_client", lambda: client)
    monkeypatch.setattr(summary_projection, "_client", lambda: client)
    return client


def _context(revision: str, stable: str | None = STABLE, read_only: bool = False):
    return SummaryCacheContext(
        f"ontology:timeseries-summary:v12:t:p:{revision}:abc",
        stable_prefix=stable,
        revision=revision,
        read_only=read_only,
        project_id=PROJECT,
    )


def _request() -> HistorySummaryRequest:
    return HistorySummaryRequest(
        start=datetime(2020, 1, 1, tzinfo=UTC),
        end=datetime(2020, 12, 31, tzinfo=UTC),
        anchor_property="role",
        projection={"measures": ["entity_count"]},
    )


def _summaries():
    return {uuid.uuid4(): [{"group": {}, "values": {"games": {"count": 1}}}]}


def _publish(context, session, summaries=None):
    value = summaries if summaries is not None else _summaries()
    summary_result_cache.write_cached_cohort_summaries(
        context, value, request=_request(), session=session
    )
    return value


def _register(branch_id=None, stable=STABLE, project_id=None):
    summary_projection.register_summary_shape(
        SummaryCacheContext("current", stable_prefix=stable),
        tenant_id=None,
        project_id=project_id or uuid.uuid4(),
        branch_id=branch_id,
        property_names=["role"],
        request=_request(),
        group_filters={},
        shape_dimensions={},
    )


def _shape_id(stable=STABLE, branch_id=None):
    return summary_projection_cache.summary_shape_id(stable, branch_id)


def _flush_redis(client):
    client.flushall()


# --- Redis is a bounded hot copy ------------------------------------------------


def test_every_redis_entry_has_a_ttl(redis_client, session) -> None:
    context = _context("r1")

    _publish(context, session)
    summary_result_cache.write_cached_cohort_sources(context, [])

    keys = [k for k in redis_client.keys("*") if b"budget" not in k]
    assert keys
    for key in keys:
        assert redis_client.ttl(key) > 0, key


def test_a_newer_revision_ages_out_the_redis_entries_it_replaces(redis_client, session) -> None:
    first, second = _context("r1"), _context("r2")
    _publish(first, session)
    _publish(second, session)

    for suffix in ("cohort-index", "cohort-summaries"):
        assert 0 < redis_client.ttl(branch_mutable_key(first.prefix, suffix)) <= 3_600
        assert redis_client.ttl(branch_mutable_key(second.prefix, suffix)) > 3_600


def test_publish_replaces_the_single_snapshot_of_the_shape(redis_client, session, rows) -> None:
    _publish(_context("r1"), session)
    _publish(_context("r2"), session)

    assert list(rows) == [_shape_id()]
    assert rows[_shape_id()].revision == "r2"


def test_a_publish_without_a_session_leaves_the_snapshot_to_the_refresh(redis_client, rows) -> None:
    summary_result_cache.write_cached_cohort_summaries(
        _context("r1"), _summaries(), request=_request()
    )

    assert rows == {}
    assert summary_result_cache.read_cached_cohort_index(_context("r1")).fresh is True


# --- Postgres is the durable copy ----------------------------------------------


def test_a_built_shape_is_served_after_redis_loses_everything(redis_client, session) -> None:
    built = _publish(_context("r1"), session)
    _flush_redis(redis_client)

    index = summary_result_cache.read_cached_cohort_index(_context("r1"), session=session)
    projection = summary_result_cache.read_cached_cohort_projection(_context("r1"), session=session)

    assert index.fresh is True and index.revision == "r1"
    assert projection.summaries == built and projection.fresh is True


def test_a_snapshot_of_an_older_revision_is_served_labeled_last_complete(
    redis_client, session
) -> None:
    built = _publish(_context("r1"), session)
    _flush_redis(redis_client)

    projection = summary_result_cache.read_cached_cohort_projection(_context("r2"), session=session)

    assert projection.summaries == built
    assert projection.fresh is False
    assert projection.revision == "r1"


def test_open_input_projection_never_serves_a_previous_revision(redis_client, session) -> None:
    old = SummaryCacheContext(
        "summary-open:r1:abc",
        stable_prefix="summary-open:shape:abc",
        revision="r1",
        project_id=PROJECT,
        open_inputs=True,
    )
    current = SummaryCacheContext(
        "summary-open:r2:abc",
        stable_prefix=old.stable_prefix,
        revision="r2",
        project_id=PROJECT,
        open_inputs=True,
    )
    _publish(old, session)
    assert summary_result_cache.read_cached_cohort_projection(current, session=session) is None
    assert not summary_projection_cache.has_servable_projection(current, session=session)
    _flush_redis(redis_client)
    assert summary_result_cache.read_cached_cohort_projection(current, session=session) is None
    assert not summary_projection_cache.has_servable_projection(current, session=session)
    assert summary_result_cache.read_cached_cohort_projection(old, session=session).fresh


def test_a_snapshot_read_refills_the_redis_hot_copy_with_a_ttl(redis_client, session) -> None:
    _publish(_context("r1"), session)
    _flush_redis(redis_client)

    refilled = branch_mutable_key(_context("r1").prefix, "cohort-summaries")
    summary_result_cache.read_cached_cohort_projection(_context("r2"), session=session)
    assert not redis_client.exists(refilled)
    summary_redis_budget.measure_if_due(redis_client)
    summary_result_cache.read_cached_cohort_projection(_context("r2"), session=session)
    assert 0 < redis_client.ttl(refilled) <= 24 * 3_600
    assert redis_client.ttl(branch_mutable_key(STABLE, POINTER)) > 0
    # The next read needs no session at all.
    assert summary_result_cache.read_cached_cohort_projection(_context("r2")).fresh is False


def test_read_only_context_serves_the_snapshot_but_publishes_nothing(
    redis_client, session, rows
) -> None:
    built = _publish(_context("r1"), session)
    _flush_redis(redis_client)
    building = _context("unavailable", read_only=True)

    served = summary_result_cache.read_cached_cohort_projection(building, session=session)
    summary_result_cache.write_cached_cohort_summaries(
        building, _summaries(), request=_request(), session=session
    )

    assert served.summaries == built and served.fresh is False
    assert rows[_shape_id()].revision == "r1"
    assert not [k for k in redis_client.keys("*") if b"unavailable" in k]


def test_ensure_snapshot_backfills_a_shape_cached_before_snapshots_existed(
    redis_client, session, rows
) -> None:
    context = _context("r1")
    _publish(context, None)
    assert rows == {}

    summary_projection_cache.ensure_snapshot(context, session)

    assert rows[_shape_id()].revision == "r1"
    assert rows[_shape_id()].summaries_payload is not None


# --- Redis failure never fails the read or the publish --------------------------


def test_a_redis_out_of_memory_error_never_fails_the_publish_or_the_read(
    redis_client, session, rows, monkeypatch
) -> None:
    def out_of_memory(*_args, **_kwargs):
        raise OOM

    monkeypatch.setattr(redis_client, "set", out_of_memory)
    monkeypatch.setattr(redis_client, "pipeline", out_of_memory)
    monkeypatch.setattr(redis_client, "eval", out_of_memory)
    context = _context("r1")

    built = _publish(context, session)  # must not raise

    assert rows[_shape_id()].revision == "r1"
    served = summary_result_cache.read_cached_cohort_projection(context, session=session)
    assert served.summaries == built and served.fresh is True


def test_a_redis_outage_is_served_from_the_snapshot(redis_client, session, monkeypatch) -> None:
    built = _publish(_context("r1"), session)

    def down(*_args, **_kwargs):
        raise redis.exceptions.ConnectionError("redis is down")

    for name in ("get", "set", "exists", "pipeline", "expire"):
        monkeypatch.setattr(redis_client, name, down)

    index = summary_result_cache.read_cached_cohort_index(_context("r2"), session=session)
    projection = summary_result_cache.read_cached_cohort_projection(_context("r2"), session=session)

    assert index is not None and index.fresh is False
    assert projection.summaries == built


def test_a_snapshot_failure_degrades_to_a_miss_and_rolls_back(
    redis_client, session, monkeypatch
) -> None:
    from sqlalchemy.exc import OperationalError

    def broken(*_args, **_kwargs):
        raise OperationalError("select", {}, Exception("db down"))

    monkeypatch.setattr(summary_snapshot_store, "load", broken)
    monkeypatch.setattr(summary_snapshot_store, "publish", broken)

    assert summary_result_cache.read_cached_cohort_index(_context("r1"), session=session) is None
    _publish(_context("r1"), session)  # the publish error is logged, not raised

    assert session.rollbacks == 2


# --- the Redis byte budget ------------------------------------------------------


def test_entries_over_the_byte_budget_skip_redis_and_are_served_from_the_snapshot(
    redis_client, session, monkeypatch
) -> None:
    monkeypatch.setattr(settings, "ontology_summary_redis_budget_bytes", 0)
    context = _context("r1")

    built = _publish(context, session)

    assert [k for k in redis_client.keys("*") if b"cohort-" in k] == []
    served = summary_result_cache.read_cached_cohort_projection(context, session=session)
    assert served.summaries == built and served.fresh is True
    # Still over budget, so serving from Postgres does not refill Redis either.
    assert [k for k in redis_client.keys("*") if b"cohort-" in k] == []


def test_writes_are_charged_and_stop_at_the_budget(redis_client, session, monkeypatch) -> None:
    first = _context("r1")
    _publish(first, session)
    used = int(redis_client.get("ontology:timeseries-summary:v12:budget:used"))
    assert used > 0
    monkeypatch.setattr(settings, "ontology_summary_redis_budget_bytes", used + 10)

    _publish(_context("r2"), session)

    assert redis_client.exists(branch_mutable_key(first.prefix, "cohort-summaries"))
    assert not redis_client.exists(branch_mutable_key(_context("r2").prefix, "cohort-summaries"))


def test_per_entity_summaries_respect_the_budget(redis_client, monkeypatch) -> None:
    monkeypatch.setattr(settings, "ontology_summary_redis_budget_bytes", 0)

    summary_result_cache.write_cached_summaries(_context("r1"), _summaries())

    assert [k for k in redis_client.keys("*") if b"budget" not in k] == []


def test_the_sweep_remeasures_the_real_keyspace(client, rows, session, monkeypatch) -> None:
    redis_client = client
    monkeypatch.setattr(summary_result_cache, "_client", lambda: redis_client)
    monkeypatch.setattr(summary_projection_cache, "_client", lambda: redis_client)
    _publish(_context("r1"), session)
    redis_client.set("ontology:timeseries-summary:v12:budget:used", 10**12)

    measured = summary_redis_budget.measure_if_due(redis_client)

    real = sum(
        redis_client.strlen(k)
        for k in redis_client.scan_iter(match="ontology:timeseries-summary:v12:*")
        if redis_client.type(k) == b"string" and b"budget" not in k
    )
    assert measured == real
    assert int(redis_client.get("ontology:timeseries-summary:v12:budget:used")) == real
    assert summary_redis_budget.measure_if_due(redis_client) is None  # rate limited


# --- registry-owned lifecycle ---------------------------------------------------


def test_registered_descriptor_expires_with_the_idle_window_and_remembers_its_prefix(
    redis_client,
) -> None:
    _register()

    (descriptor,) = summary_projection.registered_summary_shapes()
    key = summary_projection._descriptor_key(descriptor["_shape_id"])
    assert 0 < redis_client.ttl(key) <= 30 * 86_400
    assert descriptor["_stable_prefix"] == STABLE


def test_idle_shapes_are_collected_with_their_snapshot_and_active_ones_are_kept(
    redis_client, session, rows
) -> None:
    _register()
    _register(stable=STABLE + "2")
    _publish(_context("r1"), session)
    descriptors = summary_projection.registered_summary_shapes()
    idle_id = next(d["_shape_id"] for d in descriptors if d["_stable_prefix"] == STABLE)
    active = next(d["_shape_id"] for d in descriptors if d["_stable_prefix"] == STABLE + "2")
    assert idle_id in rows
    redis_client.zadd(summary_projection._LAST_READ_INDEX, {idle_id: time.time() - 31 * 86_400})

    assert summary_projection.collect_idle_shapes(session) == 1

    assert {d["_shape_id"] for d in summary_projection.registered_summary_shapes()} == {active}
    assert idle_id not in rows
    assert not redis_client.exists(branch_mutable_key(STABLE, POINTER))


def test_snapshots_no_registry_entry_names_are_collected_once_old(
    redis_client, session, rows
) -> None:
    _publish(_context("r1"), session)  # never registered
    rows[_shape_id()].updated_at = time.time() - 31 * 86_400
    _register(stable=STABLE + "kept")
    kept = _shape_id(STABLE + "kept")
    rows[kept] = SimpleNamespace(
        revision="r",
        cache_prefix="p",
        index_payload=b"x",
        summaries_payload=b"x",
        updated_at=time.time() - 40 * 86_400,
    )

    summary_projection.collect_idle_shapes(session)

    assert _shape_id() not in rows
    assert kept in rows  # a registered shape is never an orphan, whatever its age


def test_upgrade_never_collects_a_shape_that_predates_the_last_read_index(
    redis_client, session
) -> None:
    _register()
    redis_client.delete(summary_projection._LAST_READ_INDEX)

    assert summary_projection.collect_idle_shapes(session) == 0
    assert len(summary_projection.registered_summary_shapes()) == 1


def test_registry_cap_collects_the_least_recently_read_shape(redis_client, monkeypatch) -> None:
    monkeypatch.setattr(summary_projection, "_MAX_REGISTERED_SHAPES", 2)
    _register(stable=STABLE + "a")
    _register(stable=STABLE + "b")
    first = {
        d["_stable_prefix"]: d["_shape_id"] for d in summary_projection.registered_summary_shapes()
    }
    redis_client.zadd(summary_projection._LAST_READ_INDEX, {first[STABLE + "a"]: 1.0})

    _register(stable=STABLE + "c")

    prefixes = {d["_stable_prefix"] for d in summary_projection.registered_summary_shapes()}
    assert prefixes == {STABLE + "b", STABLE + "c"}


def test_shapes_of_inactive_branches_are_collected_not_requeued(
    redis_client, session, rows, monkeypatch
) -> None:
    dead_branch = uuid.uuid4()
    live_branch = uuid.uuid4()
    _register(branch_id=dead_branch, stable=STABLE + "dead")
    _register(branch_id=live_branch, stable=STABLE + "live")
    _register(branch_id=None, stable=STABLE + "main")
    with selected_branch_scope(dead_branch):
        _publish(_context("r1", stable=STABLE + "dead"), session)
        assert _shape_id(STABLE + "dead", dead_branch) in rows
    monkeypatch.setattr(
        summary_projection,
        "project_branch_is_active",
        lambda _session, branch_id: branch_id == live_branch,
    )

    kept = summary_projection.collect_unserved_shapes(
        session, summary_projection.registered_summary_shapes()
    )

    assert {d["_stable_prefix"] for d in kept} == {STABLE + "live", STABLE + "main"}
    assert _shape_id(STABLE + "dead", dead_branch) not in rows
    with selected_branch_scope(dead_branch):
        assert not redis_client.exists(branch_mutable_key(STABLE + "dead", POINTER))


def test_failed_serving_state_deletion_keeps_the_shape_registered(
    redis_client, session, monkeypatch
) -> None:
    _register()
    (descriptor,) = summary_projection.registered_summary_shapes()

    def fail(_stable_prefix):
        raise redis.RedisError("down")

    monkeypatch.setattr(summary_projection, "delete_serving_state", fail)

    assert summary_projection.forget_summary_shape(descriptor, session) is False
    assert len(summary_projection.registered_summary_shapes()) == 1


# --- refresh --------------------------------------------------------------------


def _refreshable(monkeypatch, context):
    monkeypatch.setattr(summary_projection, "summary_cache_context", lambda *_a, **_k: context)
    built = []
    monkeypatch.setattr(
        summary_projection,
        "discover_cached_cohort_sources",
        lambda *_a, **_k: built.append(1) or [],
    )
    monkeypatch.setattr(
        summary_projection, "summarize_cached_cohort", lambda *_a, **_k: {uuid.uuid4(): []}
    )
    return built


def _descriptor():
    _register()
    (descriptor,) = summary_projection.registered_summary_shapes()
    return descriptor


def test_a_never_built_shape_is_built_without_waiting_for_the_revision_to_settle(
    redis_client, session, rows, monkeypatch
) -> None:
    built = _refreshable(monkeypatch, _context("r1"))

    assert summary_projection.refresh_summary_shape(session, _descriptor()) is True
    assert built
    assert rows[_shape_id()].revision == "r1"  # published to Postgres by the worker


def test_a_stale_shape_waits_for_a_stable_revision_before_rebuilding(
    redis_client, session, rows, monkeypatch
) -> None:
    _publish(_context("r1"), session)
    current = _context("r2")
    built = _refreshable(monkeypatch, current)
    monkeypatch.setattr(settings, "ontology_summary_refresh_debounce_seconds", 30)
    descriptor = _descriptor()

    assert summary_projection.refresh_summary_shape(session, descriptor) is False
    assert summary_projection.refresh_summary_shape(session, descriptor) is False
    assert not built
    redis_client.set(branch_mutable_key(STABLE, "revision-seen"), f"r2|{time.time() - 31}")

    assert summary_projection.refresh_summary_shape(session, descriptor) is True
    assert built
    assert rows[_shape_id()].revision == "r2"
    assert summary_result_cache.read_cached_cohort_index(current).fresh is True


def test_a_new_revision_restarts_the_debounce_window(redis_client, session, monkeypatch) -> None:
    _publish(_context("r1"), session)
    built = _refreshable(monkeypatch, _context("r3"))
    monkeypatch.setattr(settings, "ontology_summary_refresh_debounce_seconds", 30)
    redis_client.set(branch_mutable_key(STABLE, "revision-seen"), f"r2|{time.time() - 600}")

    assert summary_projection.refresh_summary_shape(session, _descriptor()) is False
    assert not built


def test_refresh_never_publishes_from_a_read_only_context(
    redis_client, session, rows, monkeypatch
) -> None:
    built = _refreshable(monkeypatch, _context("unavailable", read_only=True))

    assert summary_projection.refresh_summary_shape(session, _descriptor()) is False
    assert not built and rows == {}


def test_refresh_serves_a_stale_redis_miss_from_the_snapshot_not_a_rebuild(
    redis_client, session, rows, monkeypatch
) -> None:
    _publish(_context("r1"), session)
    _flush_redis(redis_client)
    built = _refreshable(monkeypatch, _context("r1"))

    assert summary_projection.refresh_summary_shape(session, _descriptor()) is False
    assert not built  # the snapshot is current: Redis is merely refilled


# --- cold first read ------------------------------------------------------------


def test_wait_returns_as_soon_as_the_first_build_publishes(
    redis_client, session, monkeypatch
) -> None:
    monkeypatch.setattr(settings, "ontology_summary_cold_wait_seconds", 10)
    monkeypatch.setattr(summary_projection_wait, "_POLL_SECONDS", 0.02)
    monkeypatch.setattr(summary_projection_wait, "_snapshot_exists", lambda _c: False)
    context = _context("r1")
    threading.Timer(0.2, lambda: _publish(context, session)).start()

    started = time.monotonic()
    assert asyncio.run(summary_projection_wait.wait_for_summary_projection(context)) is True
    assert time.monotonic() - started < 5


def test_wait_sees_a_build_whose_redis_write_was_skipped_over_budget(
    redis_client, session, rows, monkeypatch
) -> None:
    monkeypatch.setattr(settings, "ontology_summary_cold_wait_seconds", 5)
    monkeypatch.setattr(settings, "ontology_summary_redis_budget_bytes", 0)
    monkeypatch.setattr(summary_projection_wait, "_POLL_SECONDS", 0.02)
    context = _context("r1")
    monkeypatch.setattr(
        summary_projection_wait, "_snapshot_exists", lambda ctx: _shape_id() in rows
    )
    threading.Timer(0.2, lambda: _publish(context, session)).start()

    assert asyncio.run(summary_projection_wait.wait_for_summary_projection(context)) is True


def test_wait_gives_up_at_its_budget_and_when_waiters_are_saturated(
    redis_client, monkeypatch
) -> None:
    monkeypatch.setattr(settings, "ontology_summary_cold_wait_seconds", 1)
    monkeypatch.setattr(summary_projection_wait, "_POLL_SECONDS", 0.02)
    monkeypatch.setattr(summary_projection_wait, "_snapshot_exists", lambda _c: False)
    context = _context("r1")

    assert asyncio.run(summary_projection_wait.wait_for_summary_projection(context)) is False

    held = [summary_projection_wait._WAITERS.acquire(blocking=False) for _ in range(64)]
    try:
        started = time.monotonic()
        assert asyncio.run(summary_projection_wait.wait_for_summary_projection(context)) is False
        assert time.monotonic() - started < 0.5
    finally:
        for acquired in held:
            if acquired:
                summary_projection_wait._WAITERS.release()


def test_warming_error_is_machine_readable_and_retryable() -> None:
    error = summary_projection_wait.warming_error()

    assert error.status_code == 503
    assert error.detail == {
        "code": "summary_projection_warming",
        "message": "Summary projection is warming.",
        "retry_after_seconds": 5,
    }
    assert error.headers == {"Retry-After": "5"}


def test_a_shape_that_cannot_be_collected_never_aborts_the_sweep(
    redis_client, session, rows, monkeypatch
) -> None:
    # Collecting a merged branch's shape raises BranchScopeViolation, which must
    # not escape and fail the refresh sweep.
    merged_branch = str(uuid.uuid4())
    attempts: list[str] = []

    def delete_shape(_s, shape_id):
        attempts.append(shape_id)
        if len(attempts) == 1:
            raise BranchScopeViolation("this branch was merged into Main and is read-only")
        rows.pop(shape_id, None)

    monkeypatch.setattr(summary_snapshot_store, "delete_shape", delete_shape)
    monkeypatch.setattr(summary_projection, "project_branch_is_active", lambda _s, _b: False)
    descriptors = [
        {"_shape_id": "dead-a", "branch_id": merged_branch},
        {"_shape_id": "dead-b", "branch_id": merged_branch},
        {"_shape_id": "main-live"},
    ]

    kept = summary_projection.collect_unserved_shapes(session, descriptors)

    assert [descriptor["_shape_id"] for descriptor in kept] == ["main-live"]
    assert attempts == ["dead-a", "dead-b"]
    assert session.rollbacks == 1


# --- the registry indexes shapes that can serve narrower reads --------------------------


def _row_request() -> HistorySummaryRequest:
    return HistorySummaryRequest(
        start=datetime(2025, 8, 1, tzinfo=UTC),
        end=datetime(2026, 7, 31, tzinfo=UTC),
        anchor_property="season",
        group_by=["team", "season"],
    )


def _register_row_shape(filters, stable=STABLE) -> None:
    summary_projection.register_summary_shape(
        SummaryCacheContext("current", stable_prefix=stable),
        tenant_id=None,
        project_id=PROJECT,
        branch_id=None,
        property_names=["team", "season", "points"],
        request=_row_request(),
        group_filters=filters,
        shape_dimensions={"cohort_entity_type": "person"},
    )


def _narrower_read() -> ShapeDescription:
    return ShapeDescription(
        tenant_id=None,
        project_id=PROJECT,
        branch_id=None,
        property_names=frozenset({"team", "season", "points"}),
        request=_row_request(),
        group_filters={"season": ["2025-26"], "team": ["7"]},
        shape_dimensions={"cohort_entity_type": "person"},
    )


def test_registering_a_shape_indexes_it_for_narrower_reads(redis_client, monkeypatch) -> None:
    monkeypatch.setattr(summary_projection, "queue_summary_shape_refresh", lambda _descriptor: True)

    _register_row_shape({"season": ["2025-26"]})

    found = find_supersets(redis_client, _narrower_read(), exclude_shape_id="none")
    assert [shape_id for shape_id, _ in found] == [_shape_id()]


def test_forgetting_a_shape_removes_it_from_the_index(redis_client, monkeypatch) -> None:
    monkeypatch.setattr(summary_projection, "queue_summary_shape_refresh", lambda _descriptor: True)
    _register_row_shape({"season": ["2025-26"]})

    summary_projection.forget_summary_shape(summary_projection.registered_summary_shapes()[0])

    assert find_supersets(redis_client, _narrower_read(), exclude_shape_id="none") == []


def test_a_shape_whose_descriptor_expired_is_still_forgotten(redis_client, monkeypatch) -> None:
    monkeypatch.setattr(summary_projection, "queue_summary_shape_refresh", lambda _descriptor: True)
    _register_row_shape({"season": ["2025-26"]})

    # Only the id survives: the descriptor record has expired.
    forgotten = summary_projection.forget_summary_shape({"_shape_id": _shape_id()})

    assert forgotten is True
    assert summary_projection.registered_summary_shapes() == []
