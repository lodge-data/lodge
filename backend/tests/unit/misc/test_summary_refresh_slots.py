"""Summary refreshes are capped fleet-wide and never pin a database transaction.

A tabular materialization can rewrite time series on thousands of entities of
one project. If every summary queue consumer (the warm worker and the job
executions) refreshes a different shape at once, each running parallel cohort
aggregations, the heavy queries together can exhaust Postgres memory. Failed
refreshes would then retry within seconds.
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
import uuid
from contextlib import nullcontext
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.config import settings
from backend.modules.ontology.timeseries import summary_projection
from backend.modules.ontology.timeseries.summary import HistorySummaryRequest
from backend.modules.ontology.timeseries.summary_refresh_queue import queue_key
from backend.modules.ontology.timeseries.summary_refresh_slots import (
    acquire_refresh_slot,
    slot_keys,
)
from backend.modules.ontology.timeseries.summary_refresh_state import record_failure
from backend.modules.ontology.timeseries.summary_result_cache import SummaryCacheContext
from backend.modules.ontology.timeseries.summary_worker_lease import LEASE_SECONDS
from backend.tests.support.worker_job_helpers import client as client
from backend.workers import ontology_summary as worker


def _descriptor() -> dict:
    return {"_shape_id": uuid.uuid4().hex, "branch_id": None, "tenant_id": None}


def _queue(client, descriptor: dict) -> None:
    client.set(queue_key(descriptor["_shape_id"]), "b:queued", ex=600)


@pytest.fixture
def summary_worker(client, monkeypatch):
    """The real worker body against a real Redis; only the refresh itself is stubbed."""
    monkeypatch.setattr(settings, "ontology_summary_refresh_slots", 2)
    monkeypatch.setattr(worker, "_client", lambda: client)
    monkeypatch.setattr(summary_projection, "_client", lambda: client)
    monkeypatch.setattr(worker, "_release_idle_delivery", lambda *_args: False)
    monkeypatch.setattr(worker._runtime, "get_session", lambda: nullcontext(object()))
    outcomes: dict[str, list[str]] = {"success": [], "failure": []}
    monkeypatch.setattr(
        worker, "note_refresh_success", lambda d: outcomes["success"].append(d["_shape_id"])
    )
    monkeypatch.setattr(
        worker, "note_refresh_failure", lambda d: outcomes["failure"].append(d["_shape_id"])
    )
    return outcomes


def test_refreshes_beyond_the_cap_defer_without_failure_and_are_requeued(
    client, monkeypatch, summary_worker
):
    descriptors = [_descriptor() for _ in range(6)]
    for descriptor in descriptors:
        _queue(client, descriptor)
    gate = threading.Event()
    lock = threading.Lock()
    running: list[str] = []
    peak = [0]

    def refresh(_session, descriptor, *, can_publish):
        with lock:
            running.append(descriptor["_shape_id"])
            peak[0] = max(peak[0], len(running))
        assert gate.wait(10)
        with lock:
            running.remove(descriptor["_shape_id"])
        return True

    monkeypatch.setattr(worker, "refresh_summary_shape", refresh)
    threads = [
        threading.Thread(target=worker.refresh_summary_projection.fn, args=(descriptor, None))
        for descriptor in descriptors
    ]
    for thread in threads:
        thread.start()
    deadline = time.monotonic() + 10
    while sum(thread.is_alive() for thread in threads) > 2 or len(running) < 2:
        assert time.monotonic() < deadline, "deferred deliveries must return without waiting"
        time.sleep(0.01)
    gate.set()
    for thread in threads:
        thread.join(10)

    assert peak[0] == 2
    refreshed = set(summary_worker["success"])
    deferred = [d for d in descriptors if d["_shape_id"] not in refreshed]
    assert len(refreshed) == 2 and len(deferred) == 4
    # A deferral is not a failure: no backoff, nothing raised to the broker.
    assert summary_worker["failure"] == []
    # Every slot is free again and no delivery still claims a deferred shape,
    # so the next sweep queues each deferred shape again.
    assert all(client.get(key) is None for key in slot_keys())
    sent: list[dict] = []
    monkeypatch.setattr(
        worker.refresh_summary_projection, "send_with_options", lambda **kw: sent.append(kw)
    )
    assert all(summary_projection.queue_summary_shape_refresh(d) for d in deferred)
    assert [kw["args"][0]["_shape_id"] for kw in sent] == [d["_shape_id"] for d in deferred]
    # And the requeued work then completes: none of it was lost.
    for descriptor in deferred:
        worker.refresh_summary_projection.fn(descriptor, None)
    assert set(summary_worker["success"]) == {d["_shape_id"] for d in descriptors}


def test_failed_refresh_releases_its_slot(client, monkeypatch, summary_worker):
    descriptor = _descriptor()
    _queue(client, descriptor)

    def refresh(*_args, **_kwargs):
        raise RuntimeError("server closed the connection unexpectedly")

    monkeypatch.setattr(worker, "refresh_summary_shape", refresh)
    with pytest.raises(RuntimeError):
        worker.refresh_summary_projection.fn(descriptor, None)

    assert summary_worker["failure"] == [descriptor["_shape_id"]]
    assert all(client.get(key) is None for key in slot_keys())


_HOLDER = """
import sys
import redis
from backend.modules.ontology.timeseries.summary_refresh_slots import acquire_refresh_slot

client = redis.Redis(unix_socket_path=sys.argv[1])
held = [acquire_refresh_slot(client) for _ in range(2)]
print("held" if all(held) else "missing", flush=True)
sys.stdin.read()
for slot in held:
    slot.release()
print("released", flush=True)
"""


def test_cap_holds_across_processes(client, monkeypatch):
    monkeypatch.setattr(settings, "ontology_summary_refresh_slots", 2)
    socket = client.connection_pool.connection_kwargs["path"]
    holder = subprocess.Popen(
        [sys.executable, "-c", _HOLDER, socket],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        env=dict(os.environ),
    )
    try:
        assert holder.stdout is not None and holder.stdin is not None
        assert holder.stdout.readline().strip() == "held"

        assert acquire_refresh_slot(client) is None
        # A holder that dies stops renewing; its slots expire within the lease.
        assert all(0 < client.ttl(key) <= LEASE_SECONDS for key in slot_keys())

        holder.stdin.close()
        assert holder.stdout.readline().strip() == "released"
        slot = acquire_refresh_slot(client)
        assert slot is not None
        slot.release()
    finally:
        holder.kill()
        holder.wait(10)


def test_burst_of_invalidations_queues_one_refresh_per_shape(client, monkeypatch):
    monkeypatch.setattr(summary_projection, "_client", lambda: client)
    sent: list[dict] = []
    monkeypatch.setattr(
        worker.refresh_summary_projection, "send_with_options", lambda **kw: sent.append(kw)
    )
    project = str(uuid.uuid4())
    shapes = [{**_descriptor(), "project_id": project} for _ in range(3)]

    for _ in range(3_300):
        for shape in shapes:
            summary_projection.queue_summary_shape_refresh(shape)

    assert sorted(kw["args"][0]["_shape_id"] for kw in sent) == sorted(
        shape["_shape_id"] for shape in shapes
    )


def test_failed_shape_is_not_requeued_until_its_backoff_ends(client, monkeypatch):
    monkeypatch.setattr(summary_projection, "_client", lambda: client)
    sent: list[dict] = []
    monkeypatch.setattr(
        worker.refresh_summary_projection, "send_with_options", lambda **kw: sent.append(kw)
    )
    descriptor = _descriptor()
    record_failure(client, descriptor["_shape_id"], 600)

    assert not summary_projection.queue_summary_shape_refresh(descriptor)
    assert sent == []

    record_failure(client, descriptor["_shape_id"], 600, now=time.time() - 86_400)
    assert summary_projection.queue_summary_shape_refresh(descriptor)
    assert len(sent) == 1


def test_lost_connection_retry_waits_for_the_database_to_recover():
    options = worker.refresh_summary_projection.options
    assert options["min_backoff"] >= 30_000
    assert options["max_retries"] == 2


def test_refresh_reads_serially_and_ends_its_transaction_before_publication(
    engine, owner_engine, client, monkeypatch
):
    context = SummaryCacheContext("current", stable_prefix="stable", revision="r1")
    owner_id = uuid.uuid4()
    observed: dict[str, object] = {}
    monkeypatch.setattr(summary_projection, "_client", lambda: client)
    monkeypatch.setattr(summary_projection, "index_shape", lambda *a, **k: None)
    monkeypatch.setattr(summary_projection, "record_verified", lambda *a, **k: None)
    monkeypatch.setattr(summary_projection, "publish_pages", lambda *a, **k: None)
    monkeypatch.setattr(summary_projection, "publish_slices", lambda *a, **k: None)
    monkeypatch.setattr(summary_projection, "summary_cache_context", lambda *a, **k: context)
    monkeypatch.setattr(summary_projection, "read_cached_cohort_index", lambda *a, **k: None)
    monkeypatch.setattr(summary_projection, "read_cached_cohort_projection", lambda *a, **k: None)
    monkeypatch.setattr(
        summary_projection,
        "discover_cached_cohort_sources",
        lambda *a, **k: [SimpleNamespace(source_ref_id=uuid.uuid4(), owner_id=owner_id)],
    )

    def summarize(session, **kwargs):
        observed["max_workers"] = kwargs["max_workers"]
        session.execute(text("SELECT 1"))  # The aggregation query opens the transaction.
        observed["pid"] = session.execute(text("SELECT pg_backend_pid()")).scalar_one()
        return {owner_id: [{"group": {}, "values": {}}]}

    def write(_context, _summaries, **kwargs):
        # The slow publication step: the reading session's backend is not
        # "idle in transaction" while it runs.
        observed["open"] = kwargs["session"].in_transaction()
        with Session(owner_engine) as probe:
            observed["state"] = probe.execute(
                text("SELECT state FROM pg_stat_activity WHERE pid = :pid"),
                {"pid": observed["pid"]},
            ).scalar_one()
        return True

    monkeypatch.setattr(summary_projection, "summarize_cached_cohort", summarize)
    monkeypatch.setattr(summary_projection, "write_cached_cohort_summaries", write)
    descriptor = {
        "tenant_id": None,
        "project_id": str(uuid.uuid4()),
        "branch_id": None,
        "property_names": ["role"],
        "request": HistorySummaryRequest(
            start=datetime(2020, 1, 1, tzinfo=UTC),
            end=datetime(2020, 12, 31, tzinfo=UTC),
            anchor_property="role",
        ).model_dump(mode="json"),
        "group_filters": {},
        "shape_dimensions": {"cohort_entity_type": "person"},
    }

    with Session(engine) as session:
        assert summary_projection.refresh_summary_shape(session, descriptor) is True
    assert observed["max_workers"] == 1
    assert observed["open"] is False
    assert observed["state"] == "idle"
