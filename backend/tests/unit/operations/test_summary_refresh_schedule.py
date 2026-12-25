"""The sweep queues a summary shape only when it needs work.

Pins the scheduling state: shapes at a verified revision are skipped, a source
revision change re-queues exactly its project branch, permanently invalid
shapes are retired, and a failing shape backs off exponentially.
"""

from __future__ import annotations

import json
import time
import uuid
from contextlib import contextmanager, nullcontext
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from backend.core.ops.tasks.system import ontology_summary_projections
from backend.modules.ontology.timeseries import (
    summary_projection,
    summary_refresh_state,
    summary_snapshot_store,
)
from backend.modules.ontology.timeseries.summary import HistorySummaryRequest
from backend.modules.ontology.timeseries.summary_projection_cache import summary_shape_id
from backend.modules.ontology.timeseries.summary_result_cache import SummaryCacheContext
from backend.tests.support.worker_job_helpers import client as client
from backend.workers import ontology_summary as worker

TENANT = uuid.uuid4()
PROJECT_A = uuid.uuid4()
PROJECT_B = uuid.uuid4()


class Harness:
    """Isolated Redis, a controllable source revision per project, and the real actor."""

    def __init__(self, monkeypatch, client) -> None:
        self.client = client
        self.revisions: dict[uuid.UUID, str] = {PROJECT_A: "rev-a1", PROJECT_B: "rev-b1"}
        self.revision_queries: list[uuid.UUID] = []
        self.sent: list[dict] = []
        self.clock = [time.time()]
        self.refresh_error: Exception | None = None
        # Durable snapshot revision per shape id; ``snapshot_fails`` drops writes.
        self.snapshots: dict[str, str | None] = {}
        self.snapshot_fails = False
        real_refresh = summary_projection.refresh_summary_shape

        def refresh(session, descriptor, **kwargs):
            if self.refresh_error is not None:
                raise self.refresh_error
            return real_refresh(session, descriptor, **kwargs)

        monkeypatch.setattr(summary_projection, "_client", lambda: self.client)
        monkeypatch.setattr(summary_projection, "publication_guard", lambda *a: nullcontext(True))
        monkeypatch.setattr(worker, "_client", lambda: self.client)
        monkeypatch.setattr(summary_projection, "index_shape", lambda *a, **k: None)
        monkeypatch.setattr(summary_projection, "unindex_shape", lambda *a, **k: None)
        monkeypatch.setattr(summary_projection, "ensure_slices", lambda *a, **k: None)
        monkeypatch.setattr(summary_projection, "ensure_snapshot", self._ensure_snapshot)
        monkeypatch.setattr(
            summary_snapshot_store, "revision_of", lambda _s, shape_id: self.snapshots.get(shape_id)
        )
        monkeypatch.setattr(summary_projection, "collect_idle_shapes", lambda _session: 0)
        monkeypatch.setattr(summary_projection, "delete_serving_state", lambda _prefix: None)
        monkeypatch.setattr(summary_snapshot_store, "delete_shape", lambda *a, **k: None)
        monkeypatch.setattr(summary_projection, "summary_cache_context", self._context)
        monkeypatch.setattr(summary_refresh_state, "summary_cache_context", self._context)
        monkeypatch.setattr(
            summary_projection,
            "read_cached_cohort_index",
            lambda *a, **k: SimpleNamespace(fresh=True),
        )
        monkeypatch.setattr(
            summary_refresh_state, "time", SimpleNamespace(time=lambda: self.clock[0])
        )
        monkeypatch.setattr(worker, "refresh_summary_shape", refresh)
        monkeypatch.setattr(
            worker.refresh_summary_projection,
            "send_with_options",
            lambda **kwargs: self.sent.append(kwargs["args"][0]),
        )
        monkeypatch.setattr(worker._runtime, "get_session", self._session)
        monkeypatch.setattr(
            "backend.core.project_branches.runtime.resolve_project_branch_argument",
            lambda branch_id: branch_id,
        )

    def _ensure_snapshot(self, context, _session) -> bool:
        if not self.snapshot_fails:
            self.snapshots[summary_shape_id(context.stable_prefix, None)] = context.revision
            return True
        raise RuntimeError("snapshot unavailable")

    @staticmethod
    @contextmanager
    def _session():
        yield SimpleNamespace()

    def _context(self, session, *, project_id, tenant_id, property_names, **kwargs):
        self.revision_queries.append(project_id)
        return SummaryCacheContext(
            "current",
            stable_prefix=f"stable:{project_id}:{sorted(property_names)}",
            revision=self.revisions[project_id],
            project_id=project_id,
            tenant_id=tenant_id,
        )

    def register(self, project_id: uuid.UUID, prop: str, group_filters=None) -> dict:
        request = HistorySummaryRequest(
            start=datetime(2020, 1, 1, tzinfo=UTC),
            end=datetime(2020, 12, 31, tzinfo=UTC),
            anchor_property=prop,
        )
        summary_projection.register_summary_shape(
            SummaryCacheContext("current", stable_prefix=f"stable:{project_id}:{[prop]}"),
            tenant_id=TENANT,
            project_id=project_id,
            branch_id=None,
            property_names=[prop],
            request=request,
            group_filters=group_filters or {},
            shape_dimensions={},
        )
        return self.sent[-1]

    def drain(self) -> int:
        """Run every queued refresh through the worker actor; return how many ran."""

        ran = 0
        while self.sent:
            descriptor = self.sent.pop(0)
            ran += 1
            try:
                worker.refresh_summary_projection.fn(descriptor, None)
            except RuntimeError:
                # A failing refresh is the scenario under test; the actor re-raises.
                pass
        return ran

    def sweep(self) -> int:
        return ontology_summary_projections.run_scheduled_ontology_summary_projection_refresh(
            SimpleNamespace()
        )

    def verify_fleet(self, per_project: int = 3) -> int:
        for project in (PROJECT_A, PROJECT_B):
            for index in range(per_project):
                self.register(project, f"prop{index}")
        self.drain()
        return per_project * 2


@pytest.fixture
def harness(monkeypatch, client) -> Harness:
    return Harness(monkeypatch, client)


def test_unchanged_shapes_are_not_requeued_after_first_verification(harness) -> None:
    total = harness.verify_fleet()
    assert len(harness.client.keys("*:verified")) == total

    passes = [harness.sweep() for _ in range(5)]

    assert passes == [0, 0, 0, 0, 0]
    assert harness.sent == []


def test_a_failed_snapshot_write_keeps_the_shape_due_until_it_lands(harness) -> None:
    harness.snapshot_fails = True
    total = harness.verify_fleet()
    assert harness.client.keys("*:verified") == []
    harness.clock[0] += 3601  # wait through the worker's failure backoff
    assert harness.sweep() == total

    harness.snapshot_fails = False
    harness.drain()
    assert harness.sweep() == 0


def test_shape_without_a_verified_revision_is_queued(harness) -> None:
    harness.verify_fleet()
    for key in harness.client.keys("*:verified"):
        harness.client.delete(key)

    assert harness.sweep() == 6


def test_revision_is_computed_once_per_project_branch_group(harness) -> None:
    harness.verify_fleet(per_project=4)
    harness.revision_queries.clear()

    harness.sweep()

    assert sorted(harness.revision_queries, key=str) == sorted([PROJECT_A, PROJECT_B], key=str)


def test_revision_change_requeues_exactly_that_projects_shapes(harness) -> None:
    harness.verify_fleet()
    harness.revisions[PROJECT_A] = "rev-a2"

    assert harness.sweep() == 3
    assert {item["project_id"] for item in harness.sent} == {str(PROJECT_A)}
    harness.drain()
    assert harness.sweep() == 0


def test_unavailable_revision_keeps_queueing_the_group(harness, monkeypatch) -> None:
    total = harness.verify_fleet()
    monkeypatch.setattr(summary_refresh_state, "summary_cache_context", lambda *a, **k: None)

    assert harness.sweep() == total


def test_skipped_shapes_still_advance_the_sweep_order(harness) -> None:
    harness.verify_fleet()
    index = summary_projection._REGISTRY_INDEX
    before = dict(harness.client.zrange(index, 0, -1, withscores=True))
    harness.clock[0] += 1.0

    assert harness.sweep() == 0

    after = dict(harness.client.zrange(index, 0, -1, withscores=True))
    assert after.keys() == before.keys()
    assert all(after[shape] > before[shape] for shape in before)


def test_debounced_or_unavailable_refresh_records_no_verified_revision(
    harness, monkeypatch
) -> None:
    descriptor = harness.register(PROJECT_A, "prop0")
    verified = summary_refresh_state.state_keys(descriptor["_shape_id"])[0]
    stale = SimpleNamespace(fresh=False)
    monkeypatch.setattr(summary_projection, "read_cached_cohort_index", lambda *a, **k: stale)
    monkeypatch.setattr(summary_projection, "revision_has_settled", lambda *a: False)

    assert (
        summary_projection.refresh_summary_shape(SimpleNamespace(commit=lambda: None), descriptor)
        is False
    )
    assert harness.client.get(verified) is None

    monkeypatch.setattr(summary_projection, "summary_cache_context", lambda *a, **k: None)
    assert (
        summary_projection.refresh_summary_shape(SimpleNamespace(commit=lambda: None), descriptor)
        is False
    )
    assert harness.client.get(verified) is None


def test_invalid_group_filter_shape_is_retired_by_the_worker(harness, caplog) -> None:
    descriptor = harness.register(PROJECT_A, "prop0", group_filters={"team": ["7"]})
    shape_id = descriptor["_shape_id"]
    assert harness.client.exists(summary_projection._descriptor_key(shape_id))

    with caplog.at_level("WARNING"):
        harness.drain()

    assert not harness.client.exists(summary_projection._descriptor_key(shape_id))
    assert harness.client.zscore(summary_projection._REGISTRY_INDEX, shape_id) is None
    assert harness.client.zscore(summary_projection._LAST_READ_INDEX, shape_id) is None
    retired = [r for r in caplog.records if "Retired invalid summary shape" in r.getMessage()]
    assert len(retired) == 1
    assert shape_id in retired[0].getMessage()
    assert str(PROJECT_A) in retired[0].getMessage()
    assert retired[0].exc_info is None
    assert not [r for r in caplog.records if r.exc_info]
    assert harness.sweep() == 0


def test_invalid_shape_that_cannot_be_retired_backs_off(harness, monkeypatch) -> None:
    descriptor = harness.register(PROJECT_A, "prop0", group_filters={"team": ["7"]})
    shape_id = descriptor["_shape_id"]
    monkeypatch.setattr(worker, "forget_summary_shape", lambda *_a, **_k: False)

    harness.drain()

    assert harness.client.exists(summary_projection._descriptor_key(shape_id))
    assert harness.client.exists(f"{summary_projection._REGISTRY_PREFIX}:{shape_id}:failure")
    assert harness.sweep() == 0


def test_failing_shape_backs_off_exponentially_and_success_clears_it(harness) -> None:
    descriptor = harness.register(PROJECT_A, "prop0")
    shape_id = descriptor["_shape_id"]
    failure_key = summary_refresh_state.state_keys(shape_id)[1]
    harness.sent.clear()
    harness.refresh_error = RuntimeError("boom")

    delays = []
    for failures in range(1, 5):
        harness.sent.append(descriptor)
        harness.drain()
        state = json.loads(harness.client.get(failure_key))
        assert state["failures"] == failures
        delays.append(state["retry_at"] - harness.clock[0])
        # Still backing off: the sweep leaves the shape alone until the time passes.
        assert harness.sweep() == 0
        harness.clock[0] = state["retry_at"] + 1

    base = summary_refresh_state.BACKOFF_BASE_SECONDS
    for index, delay in enumerate(delays):
        assert 0.8 * base * 2**index - 1 <= delay <= 1.2 * base * 2**index + 1
    assert delays == sorted(delays)

    harness.refresh_error = None
    assert harness.sweep() == 1
    harness.drain()
    assert harness.client.get(failure_key) is None
    assert harness.sweep() == 0


def test_repeated_failures_log_one_line_and_only_the_first_a_traceback(harness, caplog) -> None:
    descriptor = harness.register(PROJECT_A, "prop0")
    harness.sent.clear()
    harness.refresh_error = RuntimeError("boom")

    with caplog.at_level("WARNING"):
        for _ in range(3):
            harness.sent.append(descriptor)
            harness.drain()
            harness.clock[0] += 10 * 3_600

    assert len([r for r in caplog.records if r.exc_info]) == 1
    repeats = [r for r in caplog.records if "failed 2 times" in r.getMessage()]
    assert len(repeats) == 1
    assert repeats[0].exc_info is None


def test_backoff_is_capped(harness) -> None:
    result = None
    for _ in range(40):
        result = summary_refresh_state.record_failure(harness.client, "shape", 100, now=0.0)

    assert result is not None
    assert result[1] <= summary_refresh_state.BACKOFF_CAP_SECONDS


def test_idle_shape_stays_durable_and_read_requests_refresh(harness) -> None:
    descriptor = harness.register(PROJECT_A, "prop0")
    shape_id = descriptor["_shape_id"]
    harness.drain()
    harness.client.zadd(summary_projection._LAST_READ_INDEX, {shape_id: harness.clock[0] - 86_401})
    harness.revisions[PROJECT_A] = "rev-a2"

    assert harness.sweep() == 0
    assert harness.snapshots[shape_id] == "rev-a1"
    assert harness.client.exists(summary_projection._descriptor_key(shape_id))

    reread = harness.register(PROJECT_A, "prop0")
    assert reread["_shape_id"] == shape_id
    assert len(harness.sent) == 1
    harness.drain()
    assert harness.snapshots[shape_id] == "rev-a2"
