"""Paged summary cache preserves complete membership and falls back on missing data."""

import gc
import uuid
from types import SimpleNamespace

import pytest

from backend.config import settings
from backend.modules.ontology.timeseries import (
    summary_page_cache,
    summary_projection_cache,
    summary_redis_budget,
    summary_snapshot_store,
)
from backend.modules.ontology.timeseries.summary_cache_storage import encode_payload
from backend.modules.ontology.timeseries.summary_result_cache import SummaryCacheContext
from backend.tests.support.worker_job_helpers import client as client


@pytest.fixture(autouse=True)
def measured_budget(client):
    client.set(summary_redis_budget._USED_KEY, 0, ex=900)


@pytest.fixture
def context(client, monkeypatch):
    monkeypatch.setattr(summary_page_cache, "_client", lambda: client)
    monkeypatch.setattr(settings, "ontology_summary_redis_budget_bytes", 100_000_000)
    return SimpleNamespace(
        prefix=f"ontology:timeseries-summary:v12:{uuid.uuid4()}:r1:shape",
        revision="r1",
        read_only=False,
    )


def _summaries(count):
    return {
        uuid.UUID(int=index + 1): [{"values": {"points": {"sum": index, "count": 1}}}]
        for index in range(count)
    }


def _write(client, size):
    return summary_redis_budget.write(client, {f"test-budget:{uuid.uuid4()}": b"x" * size}, ttl=900)


def test_reads_only_selected_pages_without_losing_empty_owners(client, context):
    summaries = _summaries(600)
    empty_owner = next(iter(summaries))
    summaries[empty_owner] = []
    assert summary_page_cache.publish_pages(context, summaries, value_fields=["sum"])
    pages = summary_page_cache.read_manifest(context)
    assert pages is not None and len(pages.owners) == 600 and len(pages.offsets) == 3
    selected = [pages.owners[index] for index in (0, 255, 256, 257)]
    result = summary_page_cache.read_pages(pages, selected)
    assert result is not None and result[empty_owner] == []
    for owner in selected[1:]:
        assert result[owner][0]["values"]["points"] == {
            "sum": summaries[owner][0]["values"]["points"]["sum"]
        }
    # Damage an unused page without changing the blob length. Selected pages
    # still work; selecting the damaged page must fail rather than return part.
    start, _length = pages.offsets[2]
    client.setrange(pages.data_key, start, b"invalid")
    assert summary_page_cache.read_pages(pages, selected) == result
    assert summary_page_cache.read_pages(pages, [pages.owners[-1]]) is None


def test_collection_stays_paused_across_pages_and_is_restored_on_failure(
    client, context, monkeypatch
):
    summaries = _summaries(300)
    assert summary_page_cache.publish_pages(context, summaries)
    pages = summary_page_cache.read_manifest(context)
    assert pages is not None
    original = summary_page_cache.decode_cohort_payload
    collection_was_enabled = gc.isenabled()
    calls = []

    def decode(payload):
        calls.append(gc.isenabled())
        return original(payload)

    monkeypatch.setattr(summary_page_cache, "decode_cohort_payload", decode)
    assert summary_page_cache.read_pages(pages, pages.owners) == summaries
    assert calls == [False, False]
    assert gc.isenabled() == collection_was_enabled

    def fail(_payload):
        raise ValueError("invalid page")

    monkeypatch.setattr(summary_page_cache, "decode_cohort_payload", fail)
    assert summary_page_cache.read_pages(pages, pages.owners) is None
    assert gc.isenabled() == collection_was_enabled


def test_missing_blob_and_wrong_revision_are_not_treated_as_complete(client, context):
    assert summary_page_cache.publish_pages(context, _summaries(300))
    pages = summary_page_cache.read_manifest(context)
    assert pages is not None
    other = SimpleNamespace(
        prefix=context.prefix.replace(":r1:", ":r2:"), revision="r2", read_only=False
    )
    assert summary_page_cache.read_manifest(other) is None
    client.delete(pages.data_key)
    assert summary_page_cache.read_manifest(context) is None
    assert summary_page_cache.read_pages(pages, [pages.owners[0]]) is None


def test_budget_refusal_never_publishes_a_partial_manifest(client, context, monkeypatch):
    monkeypatch.setattr(settings, "ontology_summary_redis_budget_bytes", 0)
    assert not summary_page_cache.publish_pages(context, _summaries(300))
    assert summary_page_cache.read_manifest(context) is None
    assert not summary_page_cache.should_backfill(context)


def test_budget_counts_open_and_unrestricted_namespaces(client):
    client.set("ontology:timeseries-summary:v12:project:value", b"abc")
    client.set("ontology:timeseries-summary:v12-open:project:value", b"12345")
    assert summary_redis_budget.measure_if_due(client) == 8


def test_atomic_reservations_do_not_exceed_the_limit(client, monkeypatch):
    monkeypatch.setattr(settings, "ontology_summary_redis_budget_bytes", 10)
    assert _write(client, 7)
    assert not _write(client, 4)
    assert _write(client, 3)


def test_budget_measurement_keeps_reservations_made_during_the_scan(client, monkeypatch):
    client.set("ontology:timeseries-summary:v12:project:value", b"abc")
    monkeypatch.setattr(settings, "ontology_summary_redis_budget_bytes", 10)
    scan = client.scan_iter
    reserved = False

    def scan_with_writer(*args, **kwargs):
        nonlocal reserved
        for key in scan(*args, **kwargs):
            yield key
            if not reserved and key.endswith(b"project:value"):
                assert _write(client, 7)
                reserved = True

    monkeypatch.setattr(client, "scan_iter", scan_with_writer)
    assert summary_redis_budget.measure_if_due(client) == 3
    assert int(client.get(summary_redis_budget._USED_KEY)) == 10
    assert not _write(client, 1)


def test_small_projection_uses_the_existing_complete_snapshot(client, context):
    assert not summary_page_cache.publish_pages(context, _summaries(3))
    assert summary_page_cache.read_manifest(context) is None
    assert not summary_page_cache.should_backfill(context)


def test_superseded_pages_expire_and_collected_pages_are_deleted(client, context):
    assert summary_page_cache.publish_pages(context, _summaries(300))
    pages = summary_page_cache.read_manifest(context)
    assert pages is not None
    manifest_key = summary_page_cache._key(context, "cohort-pages")
    summary_page_cache.retire_pages(context.prefix, grace_seconds=60)
    assert 0 < client.ttl(manifest_key) <= 60
    assert 0 < client.ttl(pages.data_key) <= 60
    summary_page_cache.retire_pages(context.prefix)
    assert not client.exists(manifest_key)
    assert not client.exists(pages.data_key)


def test_worker_recovers_pages_from_a_durable_snapshot_hidden_from_the_caller(
    client, context, monkeypatch
):
    from uuid import uuid4

    context = SummaryCacheContext(
        context.prefix,
        stable_prefix="test-shape",
        revision="r1",
        project_id=uuid4(),
        open_inputs=True,
    )
    summaries = _summaries(300)
    payload = encode_payload({str(owner): rows for owner, rows in summaries.items()})
    snapshot = summary_snapshot_store.StoredSnapshot("r1", context.prefix, payload)
    monkeypatch.setattr(summary_projection_cache, "_client", lambda: client)
    monkeypatch.setattr(summary_projection_cache, "_MAX_COHORT_CACHE_BYTES", 1)
    monkeypatch.setattr(
        summary_snapshot_store,
        "load",
        lambda session, *_args: snapshot if session == "system" else None,
    )
    assert summary_projection_cache.read_cached_cohort_projection(context, session="caller") is None
    summary_page_cache.ensure_pages(context, "system")
    pages = summary_page_cache.read_manifest(context)
    assert pages is not None
    selected = pages.owners[:2]
    assert summary_page_cache.read_pages(pages, selected) == {
        owner: summaries[owner] for owner in selected
    }
