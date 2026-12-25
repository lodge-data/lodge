"""Studio agent suggestions retain authorization and use the bounded shared reader."""

import asyncio
import uuid
from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from backend.core.agent.ontology_workspace import property_merge_reads as reads
from backend.core.agent.ontology_workspace.query_tool import QueryOntologyWorkspaceTool
from backend.modules.ontology.property_values.merge_proposal_cache import (
    MergeProposalsPending,
    MergeProposalsTimedOut,
)

pytestmark = pytest.mark.unit


@pytest.fixture
def query(monkeypatch):
    project = SimpleNamespace(id=uuid.uuid4())
    tool = QueryOntologyWorkspaceTool(lambda: nullcontext(object()), project.id)
    monkeypatch.setattr(tool, "_require_read_access", lambda session: project)
    monkeypatch.setattr(reads, "unrestricted_project_access", lambda session, project_id: True)
    return tool


def _run(query, **params):
    return asyncio.run(query.execute({"action": "list_property_merge_proposals", **params}))


def test_agent_pages_suggestions_and_discloses_the_bounded_preview(query, monkeypatch):
    proposals = [{"property_name": "city"}, {"property_name": "state"}]
    monkeypatch.setattr(reads, "merge_proposals", lambda session, project: proposals)
    result = _run(query, limit=1)
    assert result["rows"] == proposals[:1]
    assert result["has_more"] is True
    assert result["next_offset"] == 1
    assert result["preview"]["distinct_value_limit"] == 50_000
    assert str(query._project_id) in result["preview"]["source_records_url"]


def test_agent_pending_is_retryable_without_claiming_an_empty_result(query, monkeypatch):
    def pending(session, project):
        raise MergeProposalsPending(retry_after=7)

    monkeypatch.setattr(reads, "merge_proposals", pending)
    result = _run(query)
    assert result["status"] == "pending"
    assert result["retry_after_seconds"] == 7
    assert "rows" not in result


def test_agent_timeout_is_terminal(query, monkeypatch):
    def timed_out(session, project):
        raise MergeProposalsTimedOut()

    monkeypatch.setattr(reads, "merge_proposals", timed_out)
    result = _run(query)
    assert result["status"] == "timed_out"
    assert "error" in result
    assert "retry_after_seconds" not in result


def test_agent_restricted_caller_never_reaches_shared_suggestions(query, monkeypatch):
    monkeypatch.setattr(reads, "unrestricted_project_access", lambda session, project_id: False)

    def forbidden(session, project):
        pytest.fail("Restricted agent must not reach the shared suggestion cache")

    monkeypatch.setattr(reads, "merge_proposals", forbidden)
    result = _run(query)
    assert "every record" in result["error"]
    assert "rows" not in result


def test_agent_real_reader_bounds_the_private_scan(query, monkeypatch):
    import time

    from backend.modules.ontology.property_values import merge, merge_proposal_cache

    monkeypatch.setattr(merge_proposal_cache, "_shared", lambda session, project_id: False)
    deadlines = []

    def slow_scan(session, project, *, deadline=None):
        deadlines.append(deadline)
        raise merge.MergeProposalsDeadline()

    monkeypatch.setattr(merge, "compute_merge_proposals", slow_scan)
    started = time.monotonic()
    result = _run(query)
    assert result["status"] == "timed_out"
    assert len(deadlines) == 1
    assert started < deadlines[0] <= time.monotonic() + 45


def test_agent_real_reader_does_not_repeat_an_inflight_scan(query, monkeypatch):
    from backend.modules.ontology.property_values import merge, merge_proposal_cache

    monkeypatch.setattr(merge_proposal_cache, "_shared", lambda session, project_id: True)
    monkeypatch.setattr(merge_proposal_cache, "_data_version", lambda session, project_id: "1")
    monkeypatch.setattr(merge_proposal_cache, "_load", lambda project_id: None)
    monkeypatch.setattr(merge_proposal_cache, "_claim_refresh", lambda project_id: False)

    def forbidden(session, project, **kwargs):
        pytest.fail("An inflight refresh must not be scanned again by an agent poll")

    monkeypatch.setattr(merge, "compute_merge_proposals", forbidden)
    result = _run(query)
    assert result["status"] == "pending"
    assert result["retry_after_seconds"] == 15
