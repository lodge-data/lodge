"""Goal lifecycle behavior at the research stream boundary."""

from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.core.agent.events import AgentEvent
from backend.core.agent.goal_state import load_goal
from backend.models.access.users import User
from backend.models.communications.agent_goals import ConversationAgentGoal
from backend.models.communications.conversations import Message
from backend.models.projects.projects import Project
from backend.tests.api.agent.conversation_test_helpers import (
    install_stream_fakes,
    seed_conversation,
    wait_for_stream_task,
)

pytestmark = pytest.mark.integration


def test_ordinary_research_turn_can_create_and_continue_an_explicit_goal(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch,
    session_factory,
) -> None:
    install_stream_fakes(monkeypatch, session_factory)
    conversation = seed_conversation(db_session, project, admin_user)
    queued_goal_ids = []
    observed_tool_names: set[str] = set()
    observed_shell_capabilities: set[str] = set()

    class GoalCreatingAgentLoop:
        def __init__(self, *args, tools, **kwargs) -> None:
            del args, kwargs
            self._tools = {tool.name(): tool for tool in tools}
            observed_tool_names.update(self._tools)
            shell = self._tools["execute_shell"]
            observed_shell_capabilities.update(shell.capability_names)
            self.full_messages: list[dict] = []
            self.total_input_tokens = 0
            self.total_output_tokens = 0

        async def run(self, messages: list[dict]):
            objective = "Enrich every remaining alumnus and verify the final coverage"
            created = await self._tools["create_goal"].execute({"objective": objective})
            goal = created["goal"]
            self.full_messages = [
                *messages,
                {"role": "assistant", "content": "The durable goal is active."},
            ]
            yield AgentEvent(
                type="tool_start",
                data={"tool": "create_goal", "input": {"objective": objective}},
            )
            yield AgentEvent(
                type="tool_result",
                data={"tool": "create_goal", "result": created, "is_error": False},
            )
            yield AgentEvent(type="goal_update", data={"goal": goal})
            yield AgentEvent(
                type="text_final",
                data={"text": "The durable goal is active.", "replaces_stream": False},
            )
            yield AgentEvent(type="done", data={})

    monkeypatch.setattr("backend.core.agent.loop.AgentLoop", GoalCreatingAgentLoop)
    monkeypatch.setattr(
        "backend.workers.agent_goals.enqueue_agent_goal_continuation",
        queued_goal_ids.append,
    )

    response = admin_client.post(
        "/api/research/stream",
        json={
            "question": "Make this a durable goal and finish every remaining alumnus",
            "project_id": str(project.id),
            "conversation_id": str(conversation.id),
        },
    )

    assert response.status_code == 200, response.text
    wait_for_stream_task()
    assert "create_goal" in observed_tool_names
    assert {"create_goal", "get_goal", "update_goal"} <= observed_shell_capabilities
    deadline = time.monotonic() + 2
    while not queued_goal_ids and time.monotonic() < deadline:
        time.sleep(0.01)
    db_session.expire_all()
    goal = load_goal(db_session, conversation.id)
    assert goal is not None
    assert goal.objective == "Enrich every remaining alumnus and verify the final coverage"
    assert goal.status == "active"
    assert queued_goal_ids == [goal.id]
    assert "event: goal_update" in response.text
    assert '"goal_continues": true' in response.text
    assistant = db_session.exec(
        select(Message)
        .where(Message.conversation_id == conversation.id, Message.role == "assistant")
        .order_by(Message.created_at.desc())
    ).first()
    assert assistant is not None
    goal_events = [
        event
        for event in (assistant.metadata_json or {}).get("research_events", [])
        if event.get("type") == "goal_update"
    ]
    assert goal_events
    assert goal_events[-1]["goal"]["id"] == str(goal.id)


def test_run_to_completion_arms_goal_before_agent_starts(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch,
    session_factory,
) -> None:
    install_stream_fakes(monkeypatch, session_factory)
    conversation = seed_conversation(db_session, project, admin_user)

    response = admin_client.post(
        "/api/research/stream",
        json={
            "question": "Build all discoverable roster seasons",
            "project_id": str(project.id),
            "conversation_id": str(conversation.id),
            "run_to_completion": True,
            "goal_objective": "Build all discoverable roster seasons",
        },
    )

    assert response.status_code == 200, response.text
    wait_for_stream_task()
    db_session.expire_all()
    goal = load_goal(db_session, conversation.id)
    assert goal is not None
    assert goal.objective == "Build all discoverable roster seasons"
    assert goal.status == "active"
    assert goal.token_budget is None
    goal_response = admin_client.get(f"/api/research/conversations/{conversation.id}/goal")
    assert goal_response.status_code == 200
    assert goal_response.json()["status"] == "active"
    assert goal_response.json()["token_budget"] is None


def test_run_to_completion_replaces_a_different_unfinished_goal(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch,
    session_factory,
) -> None:
    install_stream_fakes(monkeypatch, session_factory)
    conversation = seed_conversation(db_session, project, admin_user)
    conversation_id = conversation.id
    project_id = project.id
    first = admin_client.post(
        "/api/research/stream",
        json={
            "question": "First task",
            "project_id": str(project_id),
            "conversation_id": str(conversation_id),
            "run_to_completion": True,
            "goal_objective": "First objective",
        },
    )
    assert first.status_code == 200, first.text
    wait_for_stream_task()

    second = admin_client.post(
        "/api/research/stream",
        json={
            "question": "Second task",
            "project_id": str(project_id),
            "conversation_id": str(conversation_id),
            "run_to_completion": True,
            "goal_objective": "Second objective",
        },
    )

    assert second.status_code == 200, second.text
    wait_for_stream_task()
    db_session.expire_all()
    goals = db_session.exec(
        select(ConversationAgentGoal)
        .where(ConversationAgentGoal.conversation_id == conversation_id)
        .order_by(ConversationAgentGoal.created_at)
    ).all()
    assert [(goal.objective, goal.status) for goal in goals] == [
        ("First objective", "stopped"),
        ("Second objective", "active"),
    ]
    assert goals[0].terminal_reason == "superseded by a newer operator request"


def test_ordinary_turn_preserves_an_active_durable_goal(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch,
    session_factory,
) -> None:
    install_stream_fakes(monkeypatch, session_factory)
    conversation = seed_conversation(db_session, project, admin_user)
    conversation_id = conversation.id
    project_id = project.id
    first = admin_client.post(
        "/api/research/stream",
        json={
            "question": "Open these records in a spreadsheet",
            "project_id": str(project_id),
            "conversation_id": str(conversation_id),
            "run_to_completion": True,
            "goal_objective": "Open these records in a spreadsheet",
        },
    )
    assert first.status_code == 200, first.text
    wait_for_stream_task()

    second = admin_client.post(
        "/api/research/stream",
        json={
            "question": "Find the official roster source for every team",
            "project_id": str(project_id),
            "conversation_id": str(conversation_id),
        },
    )

    assert second.status_code == 200, second.text
    wait_for_stream_task()
    db_session.expire_all()
    goal = load_goal(db_session, conversation_id)
    assert goal is not None
    assert goal.objective == "Open these records in a spreadsheet"
    assert goal.status == "active"
    assert goal.terminal_reason is None
