"""``ask_user``: post a decision card, then park on it or wait in place."""

from __future__ import annotations

import asyncio
import uuid
from datetime import timedelta

import pytest
from sqlmodel import Session, col, select

from backend.core.agent import ask_user_tool
from backend.core.agent.ask_user_tool import AskUserTool
from backend.core.agent.goal_state import create_goal
from backend.core.agent.goal_wait import AGENT_GOAL_WAITING, sweep_goal_waits
from backend.core.agent.goal_wait_kinds import (
    INPUT_REQUEST_ANSWERED_VERB,
    INPUT_REQUEST_DISMISSED_VERB,
    INPUT_REQUEST_EVENT_ASSET_KIND,
)
from backend.core.agent.loop.runner_support import _goal_event_from_tool_result
from backend.core.agent.permissions import SESSION
from backend.models.access.users import User
from backend.models.agent_input_requests import AgentInputRequest
from backend.models.base import utcnow
from backend.models.communications.agent_goals import ConversationAgentGoal
from backend.models.communications.conversations import Conversation
from backend.models.projects.projects import Project
from backend.modules.agent_input_requests import service
from backend.tests.core.agent.workspace_build_tool_test_helpers import auth_user

pytestmark = pytest.mark.integration

QUESTION = {
    "kind": "choose",
    "title": "Which sheet holds the orders?",
    "options": [
        {"value": "a", "label": "Sheet A"},
        {"value": "b", "label": "Sheet B"},
    ],
}


def _conversation(
    db_session: Session, project: Project, user: User, *, goal: bool, visible: bool = True
) -> Conversation:
    conversation = Conversation(
        project_id=project.id,
        user_id=user.id,
        title="Setup",
        visible_in_chat_list=visible,
    )
    db_session.add(conversation)
    db_session.commit()
    if goal:
        create_goal(
            db_session,
            conversation_id=conversation.id,
            objective="Connect the order data and model it",
            token_budget=None,
        )
    return conversation


def _tool(session_factory, project: Project, user: User, conversation: Conversation) -> AskUserTool:
    return AskUserTool(
        session_factory,
        project_id=project.id,
        user_id=user.id,
        conversation_id=conversation.id,
        auth_user=auth_user(user),
    )


def _answer(db_session: Session, project: Project, user: User, request_id: str, answer) -> None:
    row = db_session.get(AgentInputRequest, uuid.UUID(request_id))
    service.answer_input_request(
        db_session, project=project, row=row, answer=answer, user_id=user.id, actor=None
    )
    db_session.commit()


def test_tool_contract(session_factory, project: Project, admin_user: User, db_session) -> None:
    conversation = _conversation(db_session, project, admin_user, goal=False)
    tool = _tool(session_factory, project, admin_user, conversation)
    assert tool.mutation_kind(QUESTION) == SESSION
    assert tool.preview(QUESTION) is None
    # Delegated like any other writing tool: a viewer's agent stays read-only.
    assert tool.delegation_capabilities() is None
    assert not tool.is_read_only()
    assert service.INPUT_ANSWERED_VERB == INPUT_REQUEST_ANSWERED_VERB
    assert service.INPUT_DISMISSED_VERB == INPUT_REQUEST_DISMISSED_VERB
    assert service.INPUT_REQUEST_EVENT_ASSET_KIND == INPUT_REQUEST_EVENT_ASSET_KIND


def test_parks_the_goal_and_the_answer_wakes_it(
    session_factory, db_session: Session, project: Project, admin_user: User
) -> None:
    conversation = _conversation(db_session, project, admin_user, goal=True)
    result = asyncio.run(
        _tool(session_factory, project, admin_user, conversation).execute(QUESTION)
    )
    assert result["parked"] is True, result
    assert _goal_event_from_tool_result("ask_user", result) == {"goal": result["goal"]}
    request_id = result["request"]["id"]
    card = db_session.get(AgentInputRequest, uuid.UUID(request_id))
    assert card.requested_via == "in_app_agent"
    assert card.conversation_id == conversation.id
    goal = db_session.exec(
        select(ConversationAgentGoal).where(
            col(ConversationAgentGoal.conversation_id) == conversation.id
        )
    ).one()
    assert goal.status == AGENT_GOAL_WAITING

    # Nothing to wake on yet.
    assert sweep_goal_waits(db_session).woken_by_event == 0
    _answer(db_session, project, admin_user, request_id, "b")
    stats = sweep_goal_waits(db_session)
    assert stats.woken_by_event == 1
    db_session.refresh(goal)
    assert goal.status == "active"
    assert '"b"' in goal.wake_notice
    assert "Which sheet holds the orders?" in goal.wake_notice


def test_dismissal_wakes_the_goal_with_a_dismissal_notice(
    session_factory, db_session: Session, project: Project, admin_user: User
) -> None:
    conversation = _conversation(db_session, project, admin_user, goal=True)
    result = asyncio.run(
        _tool(session_factory, project, admin_user, conversation).execute(QUESTION)
    )
    row = db_session.get(AgentInputRequest, uuid.UUID(result["request"]["id"]))
    service.dismiss_input_request(
        db_session, project=project, row=row, user_id=admin_user.id, actor=None
    )
    db_session.commit()
    assert sweep_goal_waits(db_session).woken_by_event == 1
    goal = db_session.exec(
        select(ConversationAgentGoal).where(
            col(ConversationAgentGoal.conversation_id) == conversation.id
        )
    ).one()
    assert "dismissed" in goal.wake_notice


def test_answer_state_wakes_goal_even_if_completion_event_is_missing(
    session_factory, db_session: Session, project: Project, admin_user: User
) -> None:
    conversation = _conversation(db_session, project, admin_user, goal=True)
    result = asyncio.run(
        _tool(session_factory, project, admin_user, conversation).execute(QUESTION)
    )
    row = db_session.get(AgentInputRequest, uuid.UUID(result["request"]["id"]))
    row.status = "answered"
    row.answer = "b"
    db_session.add(row)
    db_session.commit()
    stats = sweep_goal_waits(db_session)
    assert stats.woken_by_state == 1
    goal = db_session.exec(
        select(ConversationAgentGoal).where(
            col(ConversationAgentGoal.conversation_id) == conversation.id
        )
    ).one()
    assert '"b"' in goal.wake_notice


def test_parked_wait_times_out_on_its_deadline(
    session_factory, db_session: Session, project: Project, admin_user: User
) -> None:
    conversation = _conversation(db_session, project, admin_user, goal=True)
    asyncio.run(_tool(session_factory, project, admin_user, conversation).execute(QUESTION))
    goal = db_session.exec(
        select(ConversationAgentGoal).where(
            col(ConversationAgentGoal.conversation_id) == conversation.id
        )
    ).one()
    goal.wait_deadline = utcnow() - timedelta(minutes=1)
    db_session.add(goal)
    db_session.commit()
    assert sweep_goal_waits(db_session).woken_by_deadline == 1


def test_without_a_goal_it_waits_in_place_and_times_out_clearly(
    session_factory, db_session: Session, project: Project, admin_user: User
) -> None:
    conversation = _conversation(db_session, project, admin_user, goal=False)
    tool = _tool(session_factory, project, admin_user, conversation)
    result = asyncio.run(tool.execute({**QUESTION, "wait_seconds": 0}))
    assert result["timed_out"] is True
    assert result["answered"] is False
    request_id = result["request"]["id"]
    assert "you start again by yourself with the answer" in result["message"]
    assert _goal_event_from_tool_result("ask_user", result) is None

    # Picking the same card back up returns the answer, no second card.
    _answer(db_session, project, admin_user, request_id, "a")
    again = asyncio.run(tool.execute({"request_id": request_id}))
    assert again["answered"] is True
    assert again["answer"] == "a"
    assert len(service.list_input_requests(db_session, project=project)) == 1


def test_inline_wait_returns_the_answer_when_it_arrives(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conversation = _conversation(db_session, project, admin_user, goal=False, visible=False)
    tool = _tool(session_factory, project, admin_user, conversation)
    answered = {"done": False}

    async def fake_sleep(_seconds: float) -> None:
        # The person answers while the tool is waiting.
        if not answered["done"]:
            row = db_session.exec(select(AgentInputRequest)).one()
            _answer(db_session, project, admin_user, str(row.id), "b")
            answered["done"] = True

    monkeypatch.setattr(ask_user_tool.asyncio, "sleep", fake_sleep)
    result = asyncio.run(tool.execute({**QUESTION, "wait_seconds": 60}))
    assert result["answered"] is True
    assert result["answer"] == "b"


def test_invalid_input_is_refused_without_a_card(
    session_factory, db_session: Session, project: Project, admin_user: User
) -> None:
    conversation = _conversation(db_session, project, admin_user, goal=False)
    tool = _tool(session_factory, project, admin_user, conversation)
    assert "error" in asyncio.run(tool.execute({"kind": "choose", "title": "Pick"}))
    assert "error" in asyncio.run(tool.execute({**QUESTION, "wait_seconds": 999}))
    assert "error" in asyncio.run(tool.execute({"request_id": str(uuid.uuid4())}))
    assert service.list_input_requests(db_session, project=project) == []


def test_connect_card_names_the_system_and_waits_for_the_sign_in(
    session_factory, db_session: Session, project: Project, admin_user: User
) -> None:
    conversation = _conversation(db_session, project, admin_user, goal=False)
    tool = _tool(session_factory, project, admin_user, conversation)
    ask = {"kind": "connect", "title": "Connect Google Drive", "wait_seconds": 0}
    result = asyncio.run(tool.execute({**ask, "connector_type": "google_drive"}))
    assert result["timed_out"] is True, result
    card = db_session.get(AgentInputRequest, uuid.UUID(result["request"]["id"]))
    assert (card.kind, card.connector_type) == ("connect", "google_drive")

    for connector_type in ({}, {"connector_type": "not_a_connector"}):
        refused = asyncio.run(tool.execute({**ask, **connector_type}))
        assert "connector" in refused["error"], refused
    plain = asyncio.run(tool.execute({**QUESTION, "connector_type": "google_drive"}))
    assert "connector_type" in plain["error"]
