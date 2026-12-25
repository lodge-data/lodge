from __future__ import annotations

from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from backend.config.platform import PlatformSettings
from backend.modules.ontology.identity_resolution.decisions import decisions
from backend.modules.ontology.identity_resolution.runs import durable_decisions


def test_streamed_decisions_commit_configured_batches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    candidates = [object() for _ in range(5)]
    batches: list[list[object]] = []
    durable_sessions: list[SimpleNamespace] = []

    @contextmanager
    def durable_session_factory():
        durable_session = SimpleNamespace(commits=0)

        def commit() -> None:
            durable_session.commits += 1

        durable_session.commit = commit
        durable_sessions.append(durable_session)
        yield durable_session

    def fake_write(_session, *, candidates, **_kwargs):
        batches.append(list(candidates))
        return len(candidates)

    monkeypatch.setattr(
        durable_decisions.settings,
        "resolution_decision_write_batch_size",
        2,
    )
    monkeypatch.setattr(
        durable_decisions,
        "_write_streamed_candidate_decisions",
        fake_write,
    )

    written = durable_decisions.write_streamed_decisions(
        object(),
        durable_session_factory=durable_session_factory,
        run=SimpleNamespace(id="run-id"),
        candidates=candidates,
        actor_id=None,
        stage_timings={},
    )

    assert written == 5
    assert batches == [candidates[:2], candidates[2:4], candidates[4:]]
    assert [session.commits for session in durable_sessions] == [1, 1, 1]


def test_candidate_decisions_use_pair_complete_batches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    candidates = [
        SimpleNamespace(pair_key="pair-b"),
        SimpleNamespace(pair_key="pair-a"),
        SimpleNamespace(pair_key="pair-b"),
        SimpleNamespace(pair_key="pair-c"),
        SimpleNamespace(pair_key="pair-c"),
    ]
    batches: list[list[SimpleNamespace]] = []
    sessions: list[object] = []

    def fake_write(session, *, candidates, stage_timings, **_kwargs):
        sessions.append(session)
        batches.append(list(candidates))
        stage_timings["decision_write.upsert_decisions"] = 0.25
        return len(candidates)

    monkeypatch.setattr(
        decisions.settings,
        "resolution_decision_write_batch_size",
        2,
    )
    monkeypatch.setattr(decisions, "_write_candidate_decision_batch", fake_write)
    stage_timings: dict[str, float] = {}

    written = decisions._write_candidate_decisions(
        "pipeline-session",
        run=SimpleNamespace(id="run-id"),
        candidates=candidates,
        actor_id=None,
        apply_auto_merge=True,
        stage_timings=stage_timings,
    )

    assert written == 5
    assert [[candidate.pair_key for candidate in batch] for batch in batches] == [
        ["pair-a"],
        ["pair-b", "pair-b"],
        ["pair-c", "pair-c"],
    ]
    assert sessions == ["pipeline-session"] * 3
    assert stage_timings["decision_write.upsert_decisions"] == 0.75


@pytest.mark.parametrize("value", [0, 50_001])
def test_resolution_decision_write_batch_size_is_bounded(value: int) -> None:
    with pytest.raises(ValidationError, match="resolution_decision_write_batch_size"):
        PlatformSettings(resolution_decision_write_batch_size=value)
