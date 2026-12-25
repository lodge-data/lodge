"""A full summary cache can reclaim only idle derived page blobs."""

import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
import redis

from backend.api.ontology import entity_cohort_page
from backend.config import settings
from backend.modules.ontology.timeseries import (
    summary_page_cache,
    summary_page_reclaim,
    summary_redis_budget,
)
from backend.tests.support.worker_job_helpers import client as client


@pytest.fixture(autouse=True)
def completed_measurement(client, monkeypatch):
    monkeypatch.setattr(settings, "ontology_summary_page_reclaim_enabled", True)
    client.set(summary_page_reclaim.MEASURED_KEY, "done", ex=300)
    client.set(summary_redis_budget._USED_KEY, 0, ex=900)


def _blob(prefix="ontology:timeseries-summary:v12:tenant:project:revision:shape"):
    return f"{prefix}:cohort-pages-data:{uuid.uuid4().hex}"


def _write(client, size):
    return summary_redis_budget.write(client, {f"test-budget:{uuid.uuid4()}": b"x" * size}, ttl=900)


def test_full_budget_reclaims_only_an_idle_page_blob(client, monkeypatch):
    monkeypatch.setattr(settings, "ontology_summary_redis_budget_bytes", 100)
    monkeypatch.setattr(summary_page_reclaim, "_IDLE_SECONDS", 0)
    page = _blob()
    client.set(page, b"x" * 100)
    client.set(summary_redis_budget._USED_KEY, 100)
    client.set("dramatiq:ontology_summary", "keep")
    invalid = page[:-1] + "z"
    client.set(invalid, "keep")

    assert _write(client, 1)
    assert not client.exists(page)
    assert client.get("dramatiq:ontology_summary") == b"keep"
    assert client.get(invalid) == b"keep"
    assert int(client.get(summary_redis_budget._USED_KEY)) == 1


def test_reclamation_is_disabled_during_a_mixed_version_rollout(client, monkeypatch):
    monkeypatch.setattr(settings, "ontology_summary_page_reclaim_enabled", False)
    monkeypatch.setattr(settings, "ontology_summary_redis_budget_bytes", 100)
    monkeypatch.setattr(summary_page_reclaim, "_IDLE_SECONDS", 0)
    page = _blob()
    client.set(page, b"x" * 100)
    client.set(summary_redis_budget._USED_KEY, 100)
    assert not _write(client, 1)
    assert client.exists(page)


def test_recent_page_blob_and_manifest_are_protected(client, monkeypatch):
    monkeypatch.setattr(settings, "ontology_summary_redis_budget_bytes", 100)
    monkeypatch.setattr(summary_page_reclaim, "_IDLE_SECONDS", 2)
    page = _blob()
    manifest = page.rsplit(":cohort-pages-data:", 1)[0] + ":cohort-pages"
    client.set(page, b"x" * 100)
    client.set(manifest, "current")
    client.set(summary_redis_budget._USED_KEY, 100)
    # Redis counts idle time in whole seconds, so leave one to spare.
    time.sleep(2.1)
    client.get(manifest)

    assert not _write(client, 1)
    assert client.exists(page)
    assert int(client.get(summary_redis_budget._USED_KEY)) == 100


def test_reclaimed_page_falls_back_to_a_complete_projection(client, monkeypatch):
    monkeypatch.setattr(summary_page_cache, "_client", lambda: client)
    monkeypatch.setattr(settings, "ontology_summary_redis_budget_bytes", 1_000_000)
    context = SimpleNamespace(
        prefix=f"ontology:timeseries-summary:v12:{uuid.uuid4()}:r1:shape",
        revision="r1",
        read_only=False,
    )
    summaries = {uuid.UUID(int=i + 1): [{"values": {"points": {"sum": i}}}] for i in range(300)}
    assert summary_page_cache.publish_pages(context, summaries)
    pages = summary_page_cache.read_manifest(context)
    assert pages is not None
    monkeypatch.setattr(summary_page_reclaim, "_IDLE_SECONDS", 0)
    monkeypatch.setattr(
        entity_cohort_page,
        "read_cached_cohort_projection",
        lambda *_args, **_kwargs: SimpleNamespace(summaries=summaries, fresh=True),
    )
    freed = summary_page_reclaim.reclaim_idle_pages(
        client, 1, used_key=summary_redis_budget._USED_KEY, ttl=900
    )
    assert freed > 0
    assert summary_page_cache.read_pages(pages, pages.owners[:2]) is None
    assert entity_cohort_page.read_complete_summary_page(
        object(), context, pages, pages.owners, pages.owners[:2]
    ) == {owner: summaries[owner] for owner in pages.owners[:2]}


def test_concurrent_reclaimers_do_not_double_charge_or_touch_broker(client, monkeypatch):
    monkeypatch.setattr(summary_page_reclaim, "_IDLE_SECONDS", 0)
    page = _blob()
    client.set(page, b"x" * 100)
    client.set(summary_redis_budget._USED_KEY, 100)
    client.set("dramatiq:ontology_summary", "keep")
    with ThreadPoolExecutor(max_workers=8) as pool:
        freed = list(
            pool.map(
                lambda _: summary_page_reclaim.reclaim_idle_pages(
                    client, 100, used_key=summary_redis_budget._USED_KEY, ttl=900
                ),
                range(8),
            )
        )
    assert sum(freed) == 100
    assert int(client.get(summary_redis_budget._USED_KEY)) == 0
    assert client.get("dramatiq:ontology_summary") == b"keep"


def test_unavailable_reclamation_preserves_budget_and_returns_a_miss(client, monkeypatch):
    monkeypatch.setattr(settings, "ontology_summary_redis_budget_bytes", 100)
    client.set(summary_redis_budget._USED_KEY, 100)

    def unavailable(**_kwargs):
        raise redis.ConnectionError("temporary")

    monkeypatch.setattr(client, "scan", unavailable)
    assert not _write(client, 1)
    assert int(client.get(summary_redis_budget._USED_KEY)) == 100


def test_recent_blob_is_not_reclaimed_even_without_a_manifest(client, monkeypatch):
    monkeypatch.setattr(settings, "ontology_summary_redis_budget_bytes", 100)
    monkeypatch.setattr(summary_page_reclaim, "_IDLE_SECONDS", 60)
    page = _blob()
    client.set(page, b"x" * 100)
    client.set(summary_redis_budget._USED_KEY, 100)
    assert not _write(client, 1)
    assert client.exists(page)


def test_failed_full_scan_backs_off_before_scanning_again(client, monkeypatch):
    monkeypatch.setattr(settings, "ontology_summary_redis_budget_bytes", 100)
    client.set(summary_redis_budget._USED_KEY, 100)
    original = client.scan
    calls = []

    def counted(*args, **kwargs):
        calls.append(1)
        return original(*args, **kwargs)

    monkeypatch.setattr(client, "scan", counted)
    assert not _write(client, 1)
    first_count = len(calls)
    assert first_count > 0
    assert not _write(client, 1)
    assert len(calls) == first_count
    assert client.ttl(summary_page_reclaim._BACKOFF) > 0


def test_atomic_reservation_retries_after_reclaiming_space(client, monkeypatch):
    monkeypatch.setattr(settings, "ontology_summary_redis_budget_bytes", 100)
    monkeypatch.setattr(summary_page_reclaim, "_IDLE_SECONDS", 0)
    page = _blob()
    client.set(page, b"x" * 100)
    client.set(summary_redis_budget._USED_KEY, 100)
    assert _write(client, 40)
    assert not client.exists(page)
    assert int(client.get(summary_redis_budget._USED_KEY)) == 40


def test_reclamation_waits_for_a_complete_measurement(client, monkeypatch):
    monkeypatch.setattr(settings, "ontology_summary_redis_budget_bytes", 103)
    monkeypatch.setattr(summary_page_reclaim, "_IDLE_SECONDS", 0)
    client.set("ontology:timeseries-summary:v12:project:value", b"abc")
    client.set(_blob(), b"x" * 100)
    client.set(summary_redis_budget._USED_KEY, 103)
    client.delete(summary_page_reclaim.MEASURED_KEY)
    scan = client.scan_iter
    triggered = False

    def scan_with_reclaim_and_writer(*args, **kwargs):
        nonlocal triggered
        if not triggered:
            triggered = True
            assert not _write(client, 100)
        yield from scan(*args, **kwargs)

    monkeypatch.setattr(client, "scan_iter", scan_with_reclaim_and_writer)
    assert summary_redis_budget.measure_if_due(client) == 103
    assert _write(client, 100)
    assert int(client.get(summary_redis_budget._USED_KEY)) == 103
    assert not _write(client, 1)


def test_measurement_keeps_an_atomic_write_during_scan(client, monkeypatch):
    monkeypatch.setattr(settings, "ontology_summary_redis_budget_bytes", 100)
    client.delete(summary_page_reclaim.MEASURED_KEY)
    scan = client.scan_iter
    written = False

    def scan_with_writer(*args, **kwargs):
        nonlocal written
        if not written:
            written = True
            assert summary_redis_budget.write(client, {_blob(): b"x" * 100}, ttl=900)
        yield from scan(*args, **kwargs)

    monkeypatch.setattr(client, "scan_iter", scan_with_writer)
    summary_redis_budget.measure_if_due(client)
    assert not _write(client, 1)


def test_unmeasured_counter_cannot_credit_a_page(client, monkeypatch):
    monkeypatch.setattr(summary_page_reclaim, "_IDLE_SECONDS", 0)
    client.delete(summary_page_reclaim.MEASURED_KEY)
    page = _blob()
    client.set(page, b"x" * 100)
    client.set(summary_redis_budget._USED_KEY, 100)
    assert summary_page_reclaim.reclaim_idle_pages(
        client, 1, used_key=summary_redis_budget._USED_KEY, ttl=900
    ) == 0
    assert client.exists(page)
    assert int(client.get(summary_redis_budget._USED_KEY)) == 100


def test_missing_counter_refuses_writes_until_measured(client, monkeypatch):
    monkeypatch.setattr(settings, "ontology_summary_redis_budget_bytes", 100)
    client.delete(summary_page_reclaim.MEASURED_KEY, summary_redis_budget._USED_KEY)
    client.set(_blob(), b"x" * 100)
    assert not _write(client, 1)
    assert summary_redis_budget.measure_if_due(client) == 100
    assert not _write(client, 1)


def test_oversized_atomic_writes_are_skipped(client, monkeypatch):
    monkeypatch.setattr(settings, "ontology_summary_redis_budget_bytes", 100_000_000)
    monkeypatch.setattr(summary_redis_budget, "_MAX_WRITE_BYTES", 10)
    assert not summary_redis_budget.write(client, {"too-large": b"x" * 11}, ttl=900)
    assert not client.exists("too-large")
    assert int(client.get(summary_redis_budget._USED_KEY)) == 0


def test_expired_measurement_cannot_publish_over_a_new_owner(client, monkeypatch):
    client.delete(summary_page_reclaim.MEASURED_KEY)
    client.set(summary_redis_budget._USED_KEY, 17)
    scan = client.scan_iter

    def scan_after_lease_loss(*args, **kwargs):
        client.set(summary_page_reclaim.MEASURED_KEY, "new-owner", ex=300)
        yield from scan(*args, **kwargs)

    monkeypatch.setattr(client, "scan_iter", scan_after_lease_loss)
    assert summary_redis_budget.measure_if_due(client) is None
    assert client.get(summary_page_reclaim.MEASURED_KEY) == b"new-owner"
    assert int(client.get(summary_redis_budget._USED_KEY)) == 17


def test_uncertain_accounting_never_credits_unaccounted_space(client, monkeypatch):
    monkeypatch.setattr(settings, "ontology_summary_redis_budget_bytes", 50)
    monkeypatch.setattr(summary_page_reclaim, "_IDLE_SECONDS", 0)
    page = _blob()
    client.set(page, b"x" * 100)
    client.set(summary_redis_budget._USED_KEY, 50)
    assert not _write(client, 1)
    assert client.exists(page)
    assert int(client.get(summary_redis_budget._USED_KEY)) == 50


def test_oversized_request_does_not_discard_pages_for_an_impossible_admission(client, monkeypatch):
    budget = 64 * 1024 * 1024
    monkeypatch.setattr(settings, "ontology_summary_redis_budget_bytes", budget)
    monkeypatch.setattr(summary_page_reclaim, "_IDLE_SECONDS", 0)
    page = _blob()
    client.set(page, b"x" * 100)
    client.set(summary_redis_budget._USED_KEY, budget)
    assert not _write(client, 9 * 1024 * 1024)
    assert client.exists(page)
    assert int(client.get(summary_redis_budget._USED_KEY)) == budget


def test_reclamation_never_deletes_more_than_its_byte_limit(client, monkeypatch):
    monkeypatch.setattr(summary_page_reclaim, "_IDLE_SECONDS", 0)
    monkeypatch.setattr(summary_page_reclaim, "_MAX_RECLAIM_BYTES", 100)
    pages = [_blob(), _blob()]
    for page in pages:
        client.set(page, b"x" * 80)
    client.set(summary_redis_budget._USED_KEY, 160)
    freed = summary_page_reclaim.reclaim_idle_pages(
        client, 100, used_key=summary_redis_budget._USED_KEY, ttl=900
    )
    assert freed == 80
    assert sum(client.exists(page) for page in pages) == 1
    assert int(client.get(summary_redis_budget._USED_KEY)) == 80


def test_reclamation_bounds_candidate_checks_and_resumes_a_large_scan(client, monkeypatch):
    monkeypatch.setattr(summary_page_reclaim, "_IDLE_SECONDS", 0)
    monkeypatch.setattr(summary_page_reclaim, "_SCAN_COUNT", 1000)
    monkeypatch.setattr(summary_page_reclaim, "_MAX_CANDIDATES", 5)
    pages = [_blob() for _ in range(30)]
    for page in pages:
        client.set(page, b"x" * 10)
    client.set(summary_redis_budget._USED_KEY, 300)
    target = pages[-1].encode()
    original_eval = client.eval
    checked = []

    def only_target(script, key_count, *args):
        if script == summary_page_reclaim._EVICT:
            checked.append(args[0])
            if args[0] != target:
                return 0
        return original_eval(script, key_count, *args)

    monkeypatch.setattr(client, "eval", only_target)
    freed = 0
    for _ in range(20):
        previous = len(checked)
        freed += summary_page_reclaim.reclaim_idle_pages(
            client, 1, used_key=summary_redis_budget._USED_KEY, ttl=900
        )
        assert len(checked) - previous <= 5
        if freed:
            break
    assert freed == 10
    assert not client.exists(target)


def test_sparse_scan_cursor_eventually_reaches_a_page(client, monkeypatch):
    monkeypatch.setattr(summary_page_reclaim, "_IDLE_SECONDS", 0)
    monkeypatch.setattr(summary_page_reclaim, "_SCAN_COUNT", 1)
    monkeypatch.setattr(summary_page_reclaim, "_MAX_SCANS", 1)
    page = _blob()
    for i in range(50):
        client.set(f"unrelated:{i}", "keep")
    client.set(page, b"x" * 100)
    client.set(summary_redis_budget._USED_KEY, 100)
    freed = 0
    for _ in range(200):
        freed += summary_page_reclaim.reclaim_idle_pages(
            client, 1, used_key=summary_redis_budget._USED_KEY, ttl=900
        )
        if freed:
            break
    assert freed == 100
    assert not client.exists(page)
    assert client.get("unrelated:0") == b"keep"


def test_another_reclaimer_owns_the_lock_and_is_not_interrupted(client, monkeypatch):
    monkeypatch.setattr(summary_page_reclaim, "_IDLE_SECONDS", 0)
    page = _blob()
    client.set(page, b"x" * 100)
    client.set(summary_redis_budget._USED_KEY, 100)
    client.set(summary_page_reclaim._LOCK, "another-owner", ex=30)
    assert summary_page_reclaim.reclaim_idle_pages(
        client, 1, used_key=summary_redis_budget._USED_KEY, ttl=900
    ) == 0
    assert client.exists(page)
    assert client.get(summary_page_reclaim._LOCK) == b"another-owner"
