"""Fast summary slices remain complete, revision-scoped, and budgeted."""

from uuid import uuid4

import fakeredis
import pytest

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.modules.ontology.timeseries import summary_slice_cache as cache
from backend.modules.ontology.timeseries.summary_cache_storage import encode_payload
from backend.modules.ontology.timeseries.summary_result_cache import SummaryCacheContext

pytestmark = pytest.mark.unit


def _context(revision="r1"):
    return SummaryCacheContext(revision, revision=revision, open_inputs=True)


@pytest.fixture
def client(monkeypatch):
    client = fakeredis.FakeRedis()
    monkeypatch.setattr(cache, "cache_client", lambda: client)
    def write(_client, entries, *, ttl):
        for key, value in entries.items():
            _client.set(key, value, ex=ttl)
        return True

    monkeypatch.setattr(cache.summary_redis_budget, "write", write)
    return client


def test_only_requested_slices_are_read_and_missing_values_are_empty(client):
    context = _context()
    rows = {
        '"a"': encode_payload([["owner-a", 0, {"group": {"team": "a"}}]]),
        '"b"': encode_payload([["owner-b", 0, {"group": {"team": "b"}}]]),
    }
    assert cache.publish(context, "team", rows)
    sliced = cache.load(context, ['"b"', '"not-present"'])
    assert sliced is not None and sliced.dimension == "team"
    assert sliced.payloads == {'"b"': rows['"b"']}
    assert cache.load(_context("r2"), ['"b"']) is None
    with selected_branch_scope(uuid4()):
        assert cache.load(context, ['"b"']) is None


def test_missing_or_truncated_blob_is_never_a_complete_result(client):
    context = _context()
    assert cache.publish(context, "team", {'"a"': b"payload"})
    manifest = cache.decode_payload(client.get(cache._key(context, "manifest")))
    key = cache._key(context, f"data:{manifest['token']}")
    client.set(key, b"short")
    assert cache.load(context, ['"a"']) is None
    client.delete(key)
    assert cache.load(context, ['"absent"']) is None
    assert cache.should_backfill(context)
    assert cache.publish(context, "team", {'"a"': b"replacement"})
    assert cache.load(context, ['"a"']) is None
    # Invalid compressed payloads of the correct length are invalidated as well.
    assert cache.should_backfill(context)
    valid = encode_payload([["owner", 0, {"group": {"team": "a"}}]])
    assert cache.publish(context, "team", {'"a"': valid})
    assert cache.load(context, ['"a"']).payloads == {'"a"': valid}


def test_budget_refusal_cools_down_retries(client, monkeypatch):
    context = _context()
    monkeypatch.setattr(cache.summary_redis_budget, "write", lambda *_a, **_kw: False)
    assert not cache.publish(context, "team", {'"a"': b"payload"})
    assert cache.load(context, ['"a"']) is None
    assert not cache.should_backfill(context)


def test_existing_worker_snapshot_backfills_slices_only_on_demand(client, monkeypatch):
    from types import SimpleNamespace

    from backend.modules.ontology.timeseries import summary_slices, summary_subset_proof
    from backend.modules.ontology.timeseries.summary_result_cache import CachedCohortProjection

    context = SummaryCacheContext(
        "r1", stable_prefix="shape", revision="r1", project_id=uuid4(), open_inputs=True
    )
    shape = SimpleNamespace(
        branch_id=None,
        group_filters={},
        property_names={"team"},
        request=SimpleNamespace(group_by=["team"], value_fields=["last"]),
    )
    summaries = {uuid4(): [{"group": {"team": "a"}, "values": {"team": {"last": "a"}}}]}
    monkeypatch.setattr(summary_slices, "PARTITION_MIN_CELLS", 1)
    monkeypatch.setattr(summary_slices.summary_partition_store, "revision_of", lambda *_: "r1")
    monkeypatch.setattr(
        summary_slices,
        "read_cached_cohort_projection",
        lambda *_args, **_kwargs: CachedCohortProjection(summaries, "r1", True),
    )
    summary_slices.ensure_slices(None, context, shape)
    assert cache.load(context, ['"a"']) is None
    client.set(summary_subset_proof._key(context, "requested"), "1")
    from backend.modules.ontology.timeseries.cohort import CohortSource

    owner = uuid4()
    summary_subset_proof.record_proof(
        client,
        context,
        [CohortSource(uuid4(), uuid4(), owner), CohortSource(uuid4(), uuid4(), owner)],
    )
    summary_slices.ensure_slices(None, context, shape)
    assert cache.load(context, ['"a"']) is None
    summary_subset_proof.record_proof(client, context, [CohortSource(uuid4(), uuid4(), owner)])
    assert summary_subset_proof.proof_requested(client, context)
    summary_slices.ensure_slices(None, context, shape)
    assert cache.load(context, ['"a"']) is not None


def test_worker_completes_requested_proof_before_backfilling_slices(client, monkeypatch):
    from datetime import UTC, datetime
    from types import SimpleNamespace

    from backend.modules.ontology.timeseries import summary_projection, summary_slices
    from backend.modules.ontology.timeseries import summary_subset_proof as proof
    from backend.modules.ontology.timeseries.summary import HistorySummaryRequest
    from backend.modules.ontology.timeseries.summary_descriptor import build_descriptor
    from backend.modules.ontology.timeseries.summary_projection_cache import summary_shape_id
    from backend.modules.ontology.timeseries.summary_result_cache import CachedCohortProjection

    project_id = uuid4()
    context = SummaryCacheContext(
        "revision",
        stable_prefix="shape",
        revision="revision",
        project_id=project_id,
        open_inputs=True,
    )
    request = HistorySummaryRequest(
        start=datetime(2025, 1, 1, tzinfo=UTC),
        end=datetime(2025, 12, 31, tzinfo=UTC),
        anchor_property="team",
        group_by=["team"],
        value_fields=["last"],
    )
    descriptor = build_descriptor(
        shape_id=summary_shape_id("shape", None),
        stable_prefix="shape",
        tenant_id=None,
        project_id=project_id,
        branch_id=None,
        open_inputs=True,
        property_names=["team"],
        request=request,
        group_filters={},
        shape_dimensions={},
    )
    summaries = {uuid4(): [{"group": {"team": "a"}, "values": {"team": {"last": "a"}}}]}
    client.set(proof._key(context, "requested"), "1")
    monkeypatch.setattr(summary_projection, "_client", lambda: client)
    monkeypatch.setattr(summary_projection, "index_shape", lambda *_a, **_k: None)
    monkeypatch.setattr(summary_projection, "cache_context_for_descriptor", lambda *_: context)
    monkeypatch.setattr(summary_projection, "read_cached_cohort_index", lambda *_a, **_k: None)
    monkeypatch.setattr(
        summary_projection,
        "read_cached_cohort_projection",
        lambda *_a, **_k: CachedCohortProjection(summaries, "revision", True),
    )
    monkeypatch.setattr(summary_projection, "ensure_snapshot", lambda *_: True)
    monkeypatch.setattr(summary_projection, "ensure_pages", lambda *_: None)
    monkeypatch.setattr(summary_projection, "record_verified", lambda *_: None)
    monkeypatch.setattr(proof, "anchor_owners_unique", lambda *_: True)
    monkeypatch.setattr(proof, "cache_context_for_descriptor", lambda *_: context)
    monkeypatch.setattr(summary_slices, "PARTITION_MIN_CELLS", 1)
    monkeypatch.setattr(
        summary_slices.summary_partition_store, "revision_of", lambda *_: "revision"
    )
    monkeypatch.setattr(
        summary_slices,
        "read_cached_cohort_projection",
        lambda *_a, **_k: CachedCohortProjection(summaries, "revision", True),
    )
    assert not summary_projection.refresh_summary_shape(
        SimpleNamespace(commit=lambda: None), descriptor
    )
    assert proof.source_uniqueness(client, context) is True
    assert cache.load(context, ['"a"']) is not None
