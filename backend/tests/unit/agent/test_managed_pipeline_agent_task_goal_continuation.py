from __future__ import annotations

import uuid
from types import SimpleNamespace

import backend.modules.managed_pipelines.agent_task_goal_continuation as continuation


class _RecordingSession:
    def __init__(self) -> None:
        self.added = []
        self.commits = 0

    def add(self, value) -> None:
        self.added.append(value)

    def commit(self) -> None:
        self.commits += 1


class _FakeSink:
    """Stands in for whatever invoked the task: a node here, an operation
    elsewhere. Holds the run node so existing count assertions still read it."""

    def __init__(self, run_node):
        self.run_node = run_node
        self.cancel_requested = False

    @property
    def correlation_id(self):
        return uuid.uuid4()

    @property
    def run_id(self):
        return self.run_node.run_id

    @property
    def node_key(self):
        return self.run_node.node_key

    def record_counts(self, session, **counts):
        self.run_node.counts = {**(self.run_node.counts or {}), **counts}

    def is_cancel_requested(self):
        return self.cancel_requested


def _context():
    session = _RecordingSession()
    project = SimpleNamespace(id=uuid.uuid4(), tenant_id=uuid.uuid4())
    conversation = SimpleNamespace(id=uuid.uuid4())
    run_node = SimpleNamespace(run_id=uuid.uuid4(), node_key="extract", counts={})
    sink = _FakeSink(run_node)
    agent = SimpleNamespace(full_messages=[{"role": "system"}, {"role": "assistant"}])
    return session, project, conversation, run_node, sink, agent


def _active_turn_recorder(recorded_turns):
    def record(*args, **kwargs):
        recorded_turns.append(kwargs["conversation_id"])
        return {"status": "active"}

    return record


def test_continue_active_goal_runs_until_goal_is_terminal(monkeypatch) -> None:
    session, project, conversation, run_node, sink, agent = _context()
    states = iter(
        [
            {"status": "active"},
            {"status": "active"},
            {"status": "complete"},
        ]
    )
    loop_calls = []
    recorded_turns = []

    monkeypatch.setattr(continuation, "load_agent_goal_state", lambda *args, **kwargs: next(states))
    sink.cancel_requested = False

    def fake_run_agent_loop(agent_arg, messages, **kwargs):
        loop_calls.append(messages)
        number = len(loop_calls)
        return {
            "final_text": f"continuation {number}",
            "events": [{"type": "done", "number": number}],
        }

    monkeypatch.setattr(continuation, "_run_agent_loop", fake_run_agent_loop)
    monkeypatch.setattr(
        continuation,
        "record_goal_continuation_turn",
        _active_turn_recorder(recorded_turns),
    )

    result, count = continuation.continue_active_goal(
        session,
        session_factory=lambda: None,
        agent=agent,
        initial_result={"final_text": "initial", "events": [{"type": "initial"}]},
        project=project,
        conversation=conversation,
        sink=sink,
    )

    assert count == 2
    assert result["final_text"] == "continuation 2"
    assert result["events"] == [
        {"type": "initial"},
        {"type": "done", "number": 1},
        {"type": "done", "number": 2},
    ]
    assert len(loop_calls) == 2
    assert all(call[-1]["content"].startswith("Automated continuation:") for call in loop_calls)
    messages = [item for item in session.added if hasattr(item, "metadata_json")]
    assert [message.metadata_json["continuation"] for message in messages] == [1, 2]
    assert run_node.counts["goal_continuation_count"] == 2
    assert recorded_turns == [conversation.id, conversation.id]
    assert session.commits == 2


def test_continue_active_goal_terminalizes_loop_error_before_resuming(monkeypatch) -> None:
    session, project, conversation, _run_node, sink, agent = _context()
    stopped = []
    monkeypatch.setattr(
        continuation,
        "stop_goal_after_turn_error",
        lambda *args, **kwargs: stopped.append(kwargs),
    )
    monkeypatch.setattr(
        continuation,
        "load_agent_goal_state",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("must not resume")),
    )

    result, count = continuation.continue_active_goal(
        session,
        session_factory=lambda: None,
        agent=agent,
        initial_result={
            "final_text": "",
            "events": [
                {
                    "type": "error",
                    "message": "provider refused the request",
                    "detail": "RateLimitError: 429",
                    "terminal_goal_status": "usage_limited",
                }
            ],
        },
        project=project,
        conversation=conversation,
        sink=sink,
    )

    assert count == 0
    assert result["events"][0]["type"] == "error"
    assert stopped == [
        {
            "conversation_id": conversation.id,
            "status": "usage_limited",
            "reason": "RateLimitError: 429",
        }
    ]


def test_continue_active_goal_honors_operator_cancellation(monkeypatch) -> None:
    session, project, conversation, run_node, sink, agent = _context()
    monkeypatch.setattr(
        continuation,
        "load_agent_goal_state",
        lambda *args, **kwargs: {"status": "active"},
    )
    sink.cancel_requested = True
    monkeypatch.setattr(
        continuation,
        "_run_agent_loop",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("must not run")),
    )
    initial = {"final_text": "cancelled", "events": []}

    result, count = continuation.continue_active_goal(
        session,
        session_factory=lambda: None,
        agent=agent,
        initial_result=initial,
        project=project,
        conversation=conversation,
        sink=sink,
    )

    assert result is initial
    assert count == 0
    assert session.added == []
    assert session.commits == 0


def test_continue_active_goal_stops_if_goal_turn_is_no_longer_active(monkeypatch) -> None:
    session, project, conversation, run_node, sink, agent = _context()
    monkeypatch.setattr(
        continuation,
        "load_agent_goal_state",
        lambda *args, **kwargs: {"status": "active"},
    )
    sink.cancel_requested = False
    monkeypatch.setattr(
        continuation,
        "record_goal_continuation_turn",
        lambda *args, **kwargs: {"status": "blocked"},
    )
    monkeypatch.setattr(
        continuation,
        "_run_agent_loop",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("must not run")),
    )
    initial = {"final_text": "settled", "events": []}

    result, count = continuation.continue_active_goal(
        session,
        session_factory=lambda: None,
        agent=agent,
        initial_result=initial,
        project=project,
        conversation=conversation,
        sink=sink,
    )

    assert result is initial
    assert count == 0
    assert session.added == []
    assert session.commits == 0


def test_continue_active_goal_keeps_far_off_runaway_guard(monkeypatch) -> None:
    session, project, conversation, run_node, sink, agent = _context()
    monkeypatch.setattr(continuation, "AGENT_TASK_MAX_CONTINUATIONS", 2)
    monkeypatch.setattr(
        continuation,
        "load_agent_goal_state",
        lambda *args, **kwargs: {"status": "active"},
    )
    sink.cancel_requested = False
    monkeypatch.setattr(
        continuation,
        "_run_agent_loop",
        lambda *args, **kwargs: {"final_text": "working", "events": []},
    )
    recorded_turns = []
    monkeypatch.setattr(
        continuation,
        "record_goal_continuation_turn",
        _active_turn_recorder(recorded_turns),
    )

    _, count = continuation.continue_active_goal(
        session,
        session_factory=lambda: None,
        agent=agent,
        initial_result={"final_text": "initial", "events": []},
        project=project,
        conversation=conversation,
        sink=sink,
    )

    assert count == 2
    assert recorded_turns == [conversation.id, conversation.id]
