"""Merge proposals are shared by data version and never scanned for minutes inline."""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

import pytest
import redis

import backend.modules.ontology.property_values.merge as merge_mod
from backend.modules.ontology.property_values import merge_proposal_cache as cache

pytestmark = pytest.mark.unit

PROPOSALS = [
    {
        "property_name": "state",
        "values": [{"value": "WI", "count": 2}, {"value": "wi", "count": 1}],
        "suggested_canonical": "WI",
        "reason": "case_variants",
    }
]


class _Harness:
    def __init__(self, monkeypatch: pytest.MonkeyPatch, *, shared: bool = True) -> None:
        self.version: str | None = "10.4"
        self.compute_calls: list[float | None] = []
        self.compute_result: list[dict[str, Any]] | Exception = PROPOSALS
        self.sent: list[str] = []
        monkeypatch.setattr(cache, "_shared", lambda session, project_id: shared)
        monkeypatch.setattr(cache, "_data_version", lambda session, project_id: self.version)
        monkeypatch.setattr(merge_mod, "compute_merge_proposals", self._compute)
        from backend.workers import property_merge_proposals

        monkeypatch.setattr(
            property_merge_proposals.refresh_merge_proposals_actor,
            "send",
            lambda project_id: self.sent.append(project_id),
        )

    def _compute(self, session, project, *, property_name=None, deadline=None):
        self.compute_calls.append(deadline)
        if isinstance(self.compute_result, Exception):
            raise self.compute_result
        return self.compute_result


def _project() -> Any:
    return SimpleNamespace(id=uuid.uuid4())


def test_a_shared_caller_computes_once_and_every_replica_reads_the_entry(monkeypatch):
    harness = _Harness(monkeypatch)
    project = _project()

    assert cache.merge_proposals(None, project) == PROPOSALS
    assert cache.merge_proposals(None, project) == PROPOSALS

    assert len(harness.compute_calls) == 1
    assert harness.compute_calls[0] is not None, "the inline scan must run under a deadline"
    assert harness.sent == []


def test_a_data_change_serves_the_entry_and_queues_one_refresh(monkeypatch):
    harness = _Harness(monkeypatch)
    project = _project()
    cache.merge_proposals(None, project)

    harness.version = "11.5"
    assert cache.merge_proposals(None, project) == PROPOSALS
    assert cache.merge_proposals(None, project) == PROPOSALS

    assert len(harness.compute_calls) == 1, "a stale entry is served, never rescanned inline"
    assert harness.sent == [str(project.id)], "the guard queues one refresh, not one per request"


def test_a_scan_past_the_deadline_answers_pending_and_queues_the_refresh(monkeypatch):
    harness = _Harness(monkeypatch)
    harness.compute_result = merge_mod.MergeProposalsDeadline()
    project = _project()

    with pytest.raises(cache.MergeProposalsPending) as pending:
        cache.merge_proposals(None, project)

    assert pending.value.retry_after == cache.RETRY_AFTER_SECONDS
    assert harness.sent == [str(project.id)]


def test_a_scan_already_running_answers_pending_without_scanning_again(monkeypatch):
    harness = _Harness(monkeypatch)
    project = _project()
    assert cache._claim_refresh(project.id) is True

    with pytest.raises(cache.MergeProposalsPending):
        cache.merge_proposals(None, project)

    assert harness.compute_calls == []
    assert harness.sent == []


def test_a_finished_inline_scan_releases_its_claim(monkeypatch):
    _Harness(monkeypatch)
    project = _project()

    cache.merge_proposals(None, project)

    assert cache._claim_refresh(project.id) is True


def test_a_restricted_caller_never_reads_writes_or_queues_the_shared_entry(monkeypatch):
    harness = _Harness(monkeypatch, shared=False)
    project = _project()
    cache._store(project.id, harness.version, [{"leaked": True}])

    assert cache.merge_proposals(None, project) == PROPOSALS

    harness.compute_result = merge_mod.MergeProposalsDeadline()
    with pytest.raises(cache.MergeProposalsTimedOut):
        cache.merge_proposals(None, project)
    assert harness.sent == []
    assert cache._load(project.id).proposals == [{"leaked": True}], "untouched by the caller"


def test_without_version_triggers_an_entry_expires_by_age(monkeypatch):
    harness = _Harness(monkeypatch)
    harness.version = None
    project = _project()
    cache.merge_proposals(None, project)
    entry = cache._load(project.id)
    assert entry is not None and cache._current(entry, None)

    aged = cache._Entry(
        version=None,
        computed_at=entry.computed_at - cache.UNFENCED_FRESH_SECONDS - 1,
        proposals=entry.proposals,
    )
    assert not cache._current(aged, None)


def test_forgetting_after_a_merge_forces_a_fresh_scan(monkeypatch):
    harness = _Harness(monkeypatch)
    project = _project()
    cache.merge_proposals(None, project)

    cache.forget_merge_proposals(project.id)
    cache.merge_proposals(None, project)

    assert len(harness.compute_calls) == 2


def test_an_unreachable_store_falls_back_to_the_inline_scan(monkeypatch):
    harness = _Harness(monkeypatch)

    class _Down:
        def __getattr__(self, name):
            def fail(*args, **kwargs):
                raise redis.ConnectionError("down")

            return fail

    monkeypatch.setattr(cache, "_redis", lambda: _Down())
    project = _project()

    assert cache.merge_proposals(None, project) == PROPOSALS
    assert len(harness.compute_calls) == 1


def test_the_refresh_job_recomputes_only_a_stale_entry(monkeypatch):
    harness = _Harness(monkeypatch)
    project = _project()

    cache.refresh_merge_proposals(None, project)
    assert harness.compute_calls == [None], "the background scan has no deadline"
    cache.refresh_merge_proposals(None, project)
    assert len(harness.compute_calls) == 1

    harness.version = "12.0"
    cache.refresh_merge_proposals(None, project)
    assert len(harness.compute_calls) == 2
    assert cache._load(project.id).version == "12.0"
