"""An agent that finishes without an accepted report gets one follow-up turn.

Document extraction runs could end with verified facts
in hand and no accepted ``report_operation_result`` call:
some after rejected calls ("the report was not accepted ... I therefore cannot
claim that any facts were recorded"), some without calling at all because the
agent judged a partial extraction not worth reporting. Each run failed and
wrote nothing. The runner now tells the agent, in one more turn, that the run
is about to write nothing and what to do about it. That is context, not a gate:
whatever the agent does in that turn is what the run is judged on.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from sqlmodel import Session

import backend.modules.managed_pipelines.agent_task_goal_continuation as continuation
from backend.models.automation import WorkflowAgentTask
from backend.models.projects.projects import Project
from backend.modules.ontology.operations import agent_invocation
from backend.modules.ontology.operations.agent_execution import execute_operation_agent_task
from backend.modules.ontology.operations.agent_invocation import missing_report_prompt
from backend.modules.ontology.operations.agent_result import record_agent_operation_result
from backend.tests.unit.agent.test_agent_task_effect_timing import _agent_run

pytestmark = pytest.mark.unit

_REJECTION_EVENT = {
    "type": "tool_result",
    "tool": "report_operation_result",
    "is_error": True,
    "result": {"error": "facts[0].quote has 31 words; at most 25 are allowed"},
}


class _RecordingSession:
    def __init__(self) -> None:
        self.added: list[Any] = []
        self.commits = 0

    def add(self, value: Any) -> None:
        self.added.append(value)

    def commit(self) -> None:
        self.commits += 1


class _Sink:
    def __init__(self) -> None:
        self.run_id = uuid.uuid4()
        self.node_key = "operation"
        self.cancel_requested = False

    def is_cancel_requested(self) -> bool:
        return self.cancel_requested


def _turn_context():
    session = _RecordingSession()
    project = SimpleNamespace(id=uuid.uuid4(), tenant_id=uuid.uuid4())
    conversation = SimpleNamespace(id=uuid.uuid4())
    agent = SimpleNamespace(
        full_messages=[
            {"role": "system", "content": "system"},
            {"role": "user", "content": "question"},
            {"role": "assistant", "content": "I could not complete the report."},
        ]
    )
    return session, project, conversation, _Sink(), agent


def _recording_loop(monkeypatch, calls: list[list[dict[str, Any]]]) -> None:
    def fake_loop(agent, messages, **_kwargs):
        calls.append(messages)
        return {"final_text": "Reported 9 facts.", "events": [{"type": "follow_up_done"}]}

    monkeypatch.setattr(continuation, "_run_agent_loop", fake_loop)


def test_a_missing_deliverable_gets_exactly_one_follow_up_turn(monkeypatch) -> None:
    session, project, conversation, sink, agent = _turn_context()
    calls: list[list[dict[str, Any]]] = []
    _recording_loop(monkeypatch, calls)

    result = continuation.run_follow_up_turn(
        session,
        agent,
        {"final_text": "not submitted", "events": [{"type": "first_turn"}]},
        project,
        conversation,
        sink,
        prompt_for=lambda _result: "Call report_operation_result now.",
    )

    assert len(calls) == 1
    # The agent keeps its whole transcript; only the system prompt is rebuilt
    # by the loop itself.
    assert calls[0] == [
        {"role": "user", "content": "question"},
        {"role": "assistant", "content": "I could not complete the report."},
        {"role": "user", "content": "Call report_operation_result now."},
    ]
    assert result["final_text"] == "Reported 9 facts."
    assert result["events"] == [{"type": "first_turn"}, {"type": "follow_up_done"}]
    (message,) = session.added
    assert message.role == "user"
    assert message.content == "Call report_operation_result now."
    assert message.metadata_json == {"source": "agent_task_follow_up"}
    assert session.commits == 1


def test_nothing_missing_means_no_follow_up(monkeypatch) -> None:
    session, project, conversation, sink, agent = _turn_context()
    calls: list[list[dict[str, Any]]] = []
    _recording_loop(monkeypatch, calls)
    finished = {"final_text": "Reported.", "events": []}

    result = continuation.run_follow_up_turn(
        session, agent, finished, project, conversation, sink, prompt_for=lambda _r: None
    )

    assert result is finished
    assert calls == []
    assert session.added == []


def test_a_run_that_stopped_on_a_loop_error_is_not_followed_up(monkeypatch) -> None:
    """A quota or provider outage is the thing to report; another turn hits it again."""
    session, project, conversation, sink, agent = _turn_context()
    calls: list[list[dict[str, Any]]] = []
    _recording_loop(monkeypatch, calls)
    stopped = {"final_text": "", "events": [{"type": "error", "message": "usage limit"}]}

    def must_not_ask(_result):
        raise AssertionError("an errored run must not be followed up")

    result = continuation.run_follow_up_turn(
        session, agent, stopped, project, conversation, sink, prompt_for=must_not_ask
    )

    assert result is stopped
    assert calls == []


def test_a_cancelled_run_is_not_followed_up(monkeypatch) -> None:
    session, project, conversation, sink, agent = _turn_context()
    sink.cancel_requested = True
    calls: list[list[dict[str, Any]]] = []
    _recording_loop(monkeypatch, calls)
    finished = {"final_text": "not submitted", "events": []}

    result = continuation.run_follow_up_turn(
        session,
        agent,
        finished,
        project,
        conversation,
        sink,
        prompt_for=lambda _r: "Call report_operation_result now.",
    )

    assert result is finished
    assert calls == []


def test_an_agent_that_never_reported_is_told_so(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    operation, _target, run = _agent_run(db_session, project, admin_user.id, monkeypatch)

    prompt = missing_report_prompt(
        db_session,
        run_id=run.id,
        operation_type=operation,
        result={"final_text": "I have not submitted the evidence report.", "events": []},
    )

    assert prompt is not None
    assert "you ended without calling report_operation_result" in prompt
    assert "write nothing and fail" in prompt
    assert "partial report" in prompt


def test_an_agent_that_ended_on_a_rejection_is_told_to_fix_and_resend(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    operation, _target, run = _agent_run(db_session, project, admin_user.id, monkeypatch)

    prompt = missing_report_prompt(
        db_session,
        run_id=run.id,
        operation_type=operation,
        result={"final_text": "The report was not accepted.", "events": [_REJECTION_EVENT]},
    )

    assert prompt is not None
    assert "your last report_operation_result call was rejected" in prompt
    assert "every problem with its field path" in prompt
    assert "complete report" in prompt


def test_an_accepted_report_needs_no_follow_up(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    """A rejection followed by an accepted call is a finished run."""
    operation, _target, run = _agent_run(db_session, project, admin_user.id, monkeypatch)
    record_agent_operation_result(
        db_session, run=run, operation_type=operation, values={"vendor_name": "Harbor Hardware"}
    )
    db_session.commit()

    assert (
        missing_report_prompt(
            db_session,
            run_id=run.id,
            operation_type=operation,
            result={"final_text": "Reported.", "events": [_REJECTION_EVENT]},
        )
        is None
    )


def test_an_operation_without_effects_is_not_followed_up(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    """Nothing is applied from its report, so the run succeeds without one."""
    operation, _target, run = _agent_run(
        db_session, project, admin_user.id, monkeypatch, effect_schema={}
    )

    assert (
        missing_report_prompt(
            db_session, run_id=run.id, operation_type=operation, result={"events": []}
        )
        is None
    )


def test_the_follow_up_turn_turns_a_would_be_failure_into_the_report(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    """The whole shape end to end: first turn ends without a report, the follow-up reports."""
    operation, target, run = _agent_run(db_session, project, admin_user.id, monkeypatch)
    task = WorkflowAgentTask(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="extract",
        goal_prompt="Read the invoice and report vendor_name and total.",
    )
    db_session.add(task)
    db_session.flush()
    operation.adapter_config = {"agent_task_id": str(task.id)}
    db_session.add(operation)
    db_session.commit()

    prompts: list[str | None] = []

    def fake_run_agent_task(session, **kwargs):
        first = {
            "final_text": "The report was not accepted, so nothing was recorded.",
            "events": [_REJECTION_EVENT],
        }
        prompt = kwargs["report_follow_up"](first)
        prompts.append(prompt)
        if prompt is None:
            return first
        # The follow-up turn: the agent fixes the report and it is accepted,
        # through the tool's own committed session.
        with Session(session.get_bind()) as tool_session:
            tool_run = tool_session.get(type(run), kwargs["operation_run_id"])
            record_agent_operation_result(
                tool_session,
                run=tool_run,
                operation_type=operation,
                values={"vendor_name": "Harbor Hardware", "total": 184.72},
            )
            tool_session.commit()
        return {"final_text": "Reported.", "events": [_REJECTION_EVENT]}

    monkeypatch.setattr(
        "backend.modules.managed_pipelines.agent_task_runtime._run_agent_task",
        fake_run_agent_task,
    )

    execute_operation_agent_task(db_session, run_id=run.id)
    db_session.commit()
    db_session.refresh(target)
    db_session.refresh(run)

    assert len(prompts) == 1
    assert prompts[0] is not None and "was rejected" in prompts[0]
    assert run.status == "succeeded", run.error
    assert target.properties["vendor_name"] == "Harbor Hardware"
    assert target.properties["total"] == 184.72


def test_the_runner_wires_the_follow_up_for_operation_runs(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    operation, _target, run = _agent_run(db_session, project, admin_user.id, monkeypatch)
    task = WorkflowAgentTask(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="extract",
        goal_prompt="Report vendor_name.",
    )
    db_session.add(task)
    db_session.flush()
    operation.adapter_config = {"agent_task_id": str(task.id)}
    db_session.add(operation)
    db_session.flush()
    seen: dict[str, Any] = {}

    def fake_run_agent_task(session, **kwargs):
        seen.update(kwargs)
        return {}

    monkeypatch.setattr(
        "backend.modules.managed_pipelines.agent_task_runtime._run_agent_task",
        fake_run_agent_task,
    )
    agent_invocation.invoke_agent_task_for_operation(
        db_session, run=run, operation_type=operation, sink=None
    )

    assert seen["operation_run_id"] == run.id
    assert seen["report_follow_up"]({"events": []}) is not None
