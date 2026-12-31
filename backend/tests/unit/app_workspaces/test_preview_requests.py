"""Agent preview runs are queued for any mounted app, not only a live chat block.

The claim and fulfil paths are Lua scripts, so they run against a real
host-native Redis; fakeredis has no script engine.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from backend.core.agent.app_workspace import diagnostics as app_workspace_diagnostics
from backend.modules.app_workspaces import preview_requests
from backend.modules.app_workspaces.preview_requests import (
    CLAIM_LEASE_SECONDS,
    UNCLAIMED_GRACE_SECONDS,
    claim_preview_request,
    fulfil_preview_request,
    preview_request_state,
    read_preview_request,
    record_preview_request,
)
from backend.tests.support.worker_job_helpers import client as client

OPERATOR = uuid.uuid4()


@pytest.fixture
def redis_server(client, monkeypatch):
    monkeypatch.setattr(
        "backend.modules.app_workspaces.preview_requests.redis_client.get_redis",
        lambda: client,
    )
    return client


class _Clock:
    def __init__(self, now: float) -> None:
        self.now = now

    def time(self) -> float:
        return self.now


@pytest.fixture
def clock(monkeypatch) -> _Clock:
    fake = _Clock(1_000_000.0)
    monkeypatch.setattr(preview_requests.time, "time", fake.time)
    return fake


def test_one_browser_claims_the_current_revision_once(redis_server, clock) -> None:
    workspace_id = uuid.uuid4()
    assert record_preview_request(workspace_id, 7, requested_by=OPERATOR)

    claimed = claim_preview_request(workspace_id, 7, claimant=OPERATOR)

    assert claimed is not None and claimed["revision"] == 7
    assert claim_preview_request(workspace_id, 7, claimant=OPERATOR) is None, (
        "a second tab must not rerun it"
    )
    assert preview_request_state(read_preview_request(workspace_id)) == "running_in_browser"


def test_the_browser_is_given_the_steps_to_perform(redis_server, clock) -> None:
    workspace_id = uuid.uuid4()
    steps = [{"do": "click", "on": "Rosters"}, {"do": "type", "on": "Search", "text": "zz"}]
    record_preview_request(workspace_id, 7, requested_by=OPERATOR, steps=steps)

    claimed = claim_preview_request(workspace_id, 7, claimant=OPERATOR)

    assert claimed is not None and claimed["steps"] == steps


def test_only_the_approving_operator_can_claim_the_run(redis_server, clock) -> None:
    workspace_id = uuid.uuid4()
    record_preview_request(workspace_id, 7, requested_by=OPERATOR)

    colleague = claim_preview_request(workspace_id, 7, claimant=uuid.uuid4())

    assert colleague is None, "approved app code must not start in a colleague's tab"
    assert preview_request_state(read_preview_request(workspace_id)) == "waiting_for_browser"
    assert claim_preview_request(workspace_id, 7, claimant=OPERATOR) is not None


def test_a_claim_keeps_the_request_expiry(redis_server, clock) -> None:
    workspace_id = uuid.uuid4()
    record_preview_request(workspace_id, 7, requested_by=OPERATOR)
    key = preview_requests._key(workspace_id)
    ttl_before = redis_server.ttl(key)

    claim_preview_request(workspace_id, 7, claimant=OPERATOR)

    assert 0 < redis_server.ttl(key) <= ttl_before


def test_an_abandoned_claim_can_be_reclaimed_after_its_lease(redis_server, clock) -> None:
    workspace_id = uuid.uuid4()
    record_preview_request(workspace_id, 3, requested_by=OPERATOR)
    assert claim_preview_request(workspace_id, 3, claimant=OPERATOR) is not None

    clock.now += CLAIM_LEASE_SECONDS + 1

    assert claim_preview_request(workspace_id, 3, claimant=OPERATOR) is not None


def test_a_request_for_an_older_revision_is_dropped_not_run(redis_server, clock) -> None:
    workspace_id = uuid.uuid4()
    record_preview_request(workspace_id, 4, requested_by=OPERATOR)

    assert claim_preview_request(workspace_id, 5, claimant=OPERATOR) is None
    assert read_preview_request(workspace_id) is None


def test_a_report_for_the_revision_fulfils_the_request(redis_server, clock) -> None:
    workspace_id = uuid.uuid4()
    record_preview_request(workspace_id, 9, requested_by=OPERATOR)

    fulfil_preview_request(workspace_id, 8)
    assert read_preview_request(workspace_id) is not None, "an older report fulfils nothing"

    fulfil_preview_request(workspace_id, 9)
    assert read_preview_request(workspace_id) is None


def test_request_state_separates_waiting_from_no_browser() -> None:
    requested = {"revision": 1, "requested_at": 100.0, "claimed_at": None}

    assert preview_request_state(requested, now=101.0) == "waiting_for_browser"
    assert (
        preview_request_state(requested, now=100.0 + UNCLAIMED_GRACE_SECONDS)
        == "no_browser_attached"
    )
    claimed = {**requested, "claimed_at": 105.0}
    assert preview_request_state(claimed, now=110.0) == "running_in_browser"
    assert (
        preview_request_state(claimed, now=105.0 + CLAIM_LEASE_SECONDS) == "no_browser_attached"
    ), "a claim that never reported is not a run in progress"


def _workspace(revision: int) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        name="Ops review",
        tenant_id=uuid.uuid4(),
        revision=revision,
        source_files={"src/main.tsx": "export {};"},
        dependencies={"react": "19.2.5", "react-dom": "19.2.5"},
    )


def test_agent_is_told_no_browser_is_attached(monkeypatch) -> None:
    workspace = _workspace(12)
    monkeypatch.setattr(app_workspace_diagnostics, "read_report", lambda _id: {"revision": 11})
    monkeypatch.setattr(
        app_workspace_diagnostics,
        "read_preview_request",
        lambda _id: {"revision": 12, "requested_at": 0.0, "claimed_at": None},
    )

    runtime = app_workspace_diagnostics.full_diagnostics(workspace)["runtime"]

    assert runtime["state"] == "no_browser_attached"
    assert runtime["reported_revision"] == 11
    assert runtime["matches_current_revision"] is False
    assert "Stop retrying" in runtime["guidance"]
    assert "do not request run_preview again" in runtime["guidance"]


def test_a_claimed_run_tells_the_agent_to_wait_not_rerun(monkeypatch) -> None:
    workspace = _workspace(12)
    monkeypatch.setattr(app_workspace_diagnostics, "read_report", lambda _id: None)
    monkeypatch.setattr(
        app_workspace_diagnostics,
        "read_preview_request",
        lambda _id: {"revision": 12, "requested_at": 0.0, "claimed_at": 9e18},
    )

    runtime = app_workspace_diagnostics.full_diagnostics(workspace)["runtime"]

    assert runtime["state"] == "running_in_browser"
    assert "Do not request another run_preview" in runtime["guidance"]


def test_a_current_report_wins_over_any_pending_request(monkeypatch) -> None:
    workspace = _workspace(12)
    monkeypatch.setattr(app_workspace_diagnostics, "read_report", lambda _id: {"revision": 12})
    monkeypatch.setattr(
        app_workspace_diagnostics,
        "read_preview_request",
        lambda _id: pytest.fail("a current report needs no request lookup"),
    )

    runtime = app_workspace_diagnostics.full_diagnostics(workspace)["runtime"]

    assert runtime["state"] == "current"


def test_a_request_for_another_revision_keeps_the_stale_answer(monkeypatch) -> None:
    workspace = _workspace(12)
    monkeypatch.setattr(app_workspace_diagnostics, "read_report", lambda _id: {"revision": 10})
    monkeypatch.setattr(
        app_workspace_diagnostics,
        "read_preview_request",
        lambda _id: {"revision": 11, "requested_at": 0.0, "claimed_at": None},
    )

    runtime = app_workspace_diagnostics.full_diagnostics(workspace)["runtime"]

    assert runtime["state"] == "stale"


@pytest.mark.parametrize("queued", [True, False])
def test_run_preview_queues_the_exact_revision_for_any_mounted_app(monkeypatch, queued) -> None:
    from backend.core.agent.app_workspace import preview_run

    workspace = _workspace(5)
    recorded: list[tuple[uuid.UUID, int, uuid.UUID | None, list[dict[str, str]]]] = []
    monkeypatch.setattr(preview_run, "record_agent_action", lambda *_a, **_k: True)
    monkeypatch.setattr(
        preview_run,
        "record_preview_request",
        lambda workspace_id, revision, *, requested_by, steps: (
            recorded.append((workspace_id, revision, requested_by, steps)) or queued
        ),
    )
    cleared: list[uuid.UUID] = []
    monkeypatch.setattr(preview_run, "clear_report", cleared.append)
    commits: list[bool] = []
    session = SimpleNamespace(commit=lambda: commits.append(True))

    result = preview_run.request_preview_run(
        session,  # type: ignore[arg-type]
        workspace,
        {"expected_revision": 5, "steps": [{"do": "click", "on": "Map"}]},
        invocation_context=None,
        user_id=OPERATOR,
    )

    assert recorded == [(workspace.id, 5, OPERATOR, [{"do": "click", "on": "Map"}])]
    assert cleared == [workspace.id], "the last screen's report must not answer for this one"
    assert result["command"]["steps"] == [{"do": "click", "on": "Map"}]
    assert commits == [True]
    assert result["command"]["workspace_revision"] == 5
    if queued:
        assert "no_browser_attached" in result["_llm_summary"]
    else:
        assert "could not be queued" in result["_llm_summary"]


def test_run_preview_for_a_stale_revision_queues_nothing(monkeypatch) -> None:
    from backend.core.agent.app_workspace import preview_run

    monkeypatch.setattr(
        preview_run,
        "record_preview_request",
        lambda *_a, **_k: pytest.fail("a stale run must not be queued"),
    )

    with pytest.raises(ValueError, match="revision conflict"):
        preview_run.request_preview_run(
            SimpleNamespace(commit=lambda: None),  # type: ignore[arg-type]
            _workspace(5),
            {"expected_revision": 4},
            invocation_context=None,
            user_id=None,
        )


def test_wait_stops_as_soon_as_no_browser_can_report(monkeypatch) -> None:
    from backend.modules.app_workspaces import runtime_diagnostics

    monkeypatch.setattr(runtime_diagnostics, "read_report", lambda *_a, **_k: None)
    monkeypatch.setattr(
        runtime_diagnostics.time,
        "sleep",
        lambda _seconds: pytest.fail("must not sleep once nothing is coming"),
    )

    report = runtime_diagnostics.wait_for_report(
        uuid.uuid4(), revision=3, timeout_seconds=15, nothing_coming=lambda: True
    )

    assert report is None


def test_waiting_is_pointless_only_without_a_live_request(monkeypatch) -> None:
    workspace = _workspace(4)
    requests = iter(
        [
            None,
            {"revision": 3, "requested_at": 9e18, "claimed_at": None},
            {"revision": 4, "requested_at": 0.0, "claimed_at": None},
            {"revision": 4, "requested_at": 9e18, "claimed_at": None},
        ]
    )
    monkeypatch.setattr(
        app_workspace_diagnostics, "read_preview_request", lambda _id: next(requests)
    )

    outcomes = [app_workspace_diagnostics.browser_run_cannot_report(workspace) for _ in range(4)]

    assert outcomes == [True, True, True, False]


def test_an_unreachable_queue_is_reported_not_raised(monkeypatch) -> None:
    def unreachable():
        raise ConnectionError("redis down")

    monkeypatch.setattr(
        "backend.modules.app_workspaces.preview_requests.redis_client.get_redis", unreachable
    )
    workspace_id = uuid.uuid4()

    assert record_preview_request(workspace_id, 2, requested_by=OPERATOR) is False
    assert read_preview_request(workspace_id) is None
    fulfil_preview_request(workspace_id, 2)
