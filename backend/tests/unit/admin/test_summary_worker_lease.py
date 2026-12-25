"""Summary ownership survives long jobs and expires after a dead worker."""

import time
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

import pytest

from backend.modules.ontology.timeseries import summary_projection
from backend.modules.ontology.timeseries import summary_worker_lease as leases
from backend.modules.ontology.timeseries.summary_publication_guard import publication_guard
from backend.modules.ontology.timeseries.summary_result_cache import SummaryCacheContext
from backend.tests.unit.tabular.test_summary_projection import _request
from backend.tests.support.worker_job_helpers import client as client


def test_lease_renews_both_owner_and_queue_while_worker_is_alive(client, monkeypatch):
    monkeypatch.setattr(leases, "LEASE_SECONDS", 2)
    monkeypatch.setattr(leases, "RENEW_SECONDS", 0.1)
    client.set("queued", "1", ex=2)
    lease = leases.SummaryWorkerLease(client, "owner", companion_keys=("queued",))
    assert lease.acquire()
    try:
        time.sleep(2.2)
        assert lease.owned()
        assert client.exists("queued")
    finally:
        lease.release()
    assert not client.exists("owner", "queued")


def test_dead_worker_expires_and_cannot_release_its_successor(client, monkeypatch):
    monkeypatch.setattr(leases, "LEASE_SECONDS", 1)
    monkeypatch.setattr(leases, "RENEW_SECONDS", 100)
    client.set("queued", "1", ex=1)
    old = leases.SummaryWorkerLease(client, "owner", companion_keys=("queued",))
    assert old.acquire()
    time.sleep(1.1)
    assert not old.owned()
    client.set("queued", "1", ex=10)
    successor = leases.SummaryWorkerLease(client, "owner", companion_keys=("queued",))
    assert successor.acquire()
    try:
        old.release()
        assert successor.owned()
        assert client.exists("queued")
    finally:
        successor.release()


def test_integrity_proof_cannot_publish_after_ownership_changes(client):
    client.set("owner", "old")
    lease = leases.SummaryWorkerLease(client, "owner", token="old")
    assert lease.adopt()
    try:
        client.set("owner", "successor")
        assert not lease.publish("proof", "complete", 60)
        assert client.get("proof") is None
    finally:
        lease.release()
    assert client.get("owner") == b"successor"


@pytest.mark.parametrize("interrupted_at", ["acquire", "release"])
def test_interrupted_database_lock_cannot_return_to_pool(interrupted_at):
    engine = MagicMock()
    conn = engine.connect.return_value.execution_options.return_value.__enter__.return_value
    if interrupted_at == "acquire":
        conn.execute.side_effect = KeyboardInterrupt
    else:
        conn.execute.return_value.scalar_one.return_value = True
        conn.execute.side_effect = [conn.execute.return_value, KeyboardInterrupt()]
    session = SimpleNamespace(get_bind=lambda: SimpleNamespace(engine=engine))
    with pytest.raises(KeyboardInterrupt):
        with publication_guard(session, "shape"):
            pass
    conn.invalidate.assert_called_once()


@pytest.mark.parametrize("blocked", ["publication", "queue"])
def test_fresh_cache_backfill_requires_publication_and_queue_ownership(
    client, monkeypatch, blocked
):
    context = SummaryCacheContext("current", stable_prefix="stable", revision="r1")
    descriptor = {
        "tenant_id": None,
        "project_id": str(uuid4()),
        "branch_id": None,
        "property_names": ["role"],
        "request": _request().model_dump(mode="json"),
        "group_filters": {},
        "shape_dimensions": {"cohort_entity_type": "person"},
    }
    writes = []
    monkeypatch.setattr(summary_projection, "_client", lambda: client)
    monkeypatch.setattr(summary_projection, "index_shape", lambda *a, **k: None)
    monkeypatch.setattr(summary_projection, "summary_cache_context", lambda *a, **k: context)
    monkeypatch.setattr(
        summary_projection, "publication_guard", lambda *a: nullcontext(blocked != "publication")
    )
    monkeypatch.setattr(
        summary_projection, "read_cached_cohort_index", lambda *a, **k: SimpleNamespace(fresh=True)
    )
    monkeypatch.setattr(summary_projection, "ensure_snapshot", lambda *a: writes.append(True))
    assert not summary_projection.refresh_summary_shape(
        SimpleNamespace(commit=lambda: None), descriptor, can_publish=lambda: blocked != "queue"
    )
    assert not writes


@pytest.mark.parametrize("lost", ["refresh", "queue", "publication"])
def test_refresh_never_publishes_after_losing_ownership(client, monkeypatch, lost):
    context = SummaryCacheContext("current", stable_prefix="stable", revision="r1")
    descriptor = {
        "tenant_id": None,
        "project_id": str(uuid4()),
        "branch_id": None,
        "property_names": ["role"],
        "request": _request().model_dump(mode="json"),
        "group_filters": {},
        "shape_dimensions": {"cohort_entity_type": "person"},
    }
    writes = []
    monkeypatch.setattr(summary_projection, "_client", lambda: client)
    monkeypatch.setattr(summary_projection, "index_shape", lambda *a, **k: None)
    monkeypatch.setattr(
        summary_projection, "publication_guard", lambda *a: nullcontext(lost != "publication")
    )
    monkeypatch.setattr(summary_projection, "summary_cache_context", lambda *a, **k: context)
    monkeypatch.setattr(summary_projection, "read_cached_cohort_index", lambda *a, **k: None)
    monkeypatch.setattr(summary_projection, "read_cached_cohort_projection", lambda *a, **k: None)
    monkeypatch.setattr(summary_projection, "discover_cached_cohort_sources", lambda *a, **k: [])
    monkeypatch.setattr(
        summary_projection, "write_cached_cohort_summaries", lambda *a, **k: writes.append(1)
    )

    def summarize(*args, **kwargs):
        if lost == "refresh":
            client.set(summary_projection._refresh_lock_key(context), "successor", ex=90)
        return {}

    monkeypatch.setattr(summary_projection, "summarize_cached_cohort", summarize)
    assert not summary_projection.refresh_summary_shape(
        SimpleNamespace(commit=lambda: None), descriptor, can_publish=lambda: lost != "queue"
    )
    assert not writes
    if lost == "refresh":
        assert client.get(summary_projection._refresh_lock_key(context)) == b"successor"
