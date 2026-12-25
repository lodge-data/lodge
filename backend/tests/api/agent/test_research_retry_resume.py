"""Retry keeps completed tool work and resumes through the authorized stream route."""

from __future__ import annotations

import copy
import uuid

import pytest
from sqlmodel import select

from backend.core.agent.events import AgentEvent
from backend.core.agent.goal_state import load_goal
from backend.models.communications.conversations import Message
from backend.tests.api.agent.conversation_test_helpers import (
    install_stream_fakes,
    seed_conversation,
    wait_for_stream_task,
)

pytestmark = pytest.mark.integration


def test_retry_resumes_failed_model_step_without_replaying_completed_work(
    admin_client, db_session, project, admin_user, monkeypatch, session_factory
):
    install_stream_fakes(monkeypatch, session_factory)
    conversation = seed_conversation(db_session, project, admin_user)
    inputs = []
    states = []
    completed_writes = []
    checkpoint = {"version": 1, "provider": "openai", "model": "test-model", "items": []}

    class InterruptedAgent:
        def __init__(self, **kwargs):
            self.full_messages = []
            self.model_session_state = checkpoint
            self.total_input_tokens = self.total_output_tokens = 0
            states.append(kwargs["model_session_state"])

        async def run(self, messages):
            inputs.append(copy.deepcopy(messages))
            self.full_messages = list(messages)
            if len(inputs) == 1:
                completed_writes.append("saved-record")
                self.full_messages.extend(
                    [
                        {
                            "role": "assistant",
                            "content": None,
                            "tool_calls": [
                                {
                                    "id": "saved-write",
                                    "type": "function",
                                    "function": {"name": "save_record", "arguments": "{}"},
                                }
                            ],
                        },
                        {
                            "role": "tool",
                            "tool_call_id": "saved-write",
                            "content": "record persisted",
                        },
                    ]
                )
                yield AgentEvent(
                    type="tool_result",
                    data={
                        "tool": "save_record",
                        "tool_call_id": "saved-write",
                        "result": {"saved": True},
                    },
                )
                yield AgentEvent(
                    type="error",
                    data={
                        "message": "Rate limited",
                        "detail": "429 Too Many Requests",
                        "terminal_goal_status": "usage_limited",
                    },
                )
            else:
                self.full_messages.append(
                    {"role": "assistant", "content": "Finished remaining work"}
                )
                yield AgentEvent(type="text_final", data={"text": "Finished remaining work"})
            yield AgentEvent(type="done", data={})

    monkeypatch.setattr("backend.core.agent.loop.AgentLoop", InterruptedAgent)
    body = {"project_id": str(project.id), "conversation_id": str(conversation.id)}
    first = admin_client.post(
        "/api/research/stream",
        json={
            **body,
            "question": "Research and save all records",
            "run_to_completion": True,
        },
    )
    assert first.status_code == 200, first.text
    wait_for_stream_task()
    db_session.expire_all()
    before = db_session.exec(
        select(Message).where(Message.conversation_id == conversation.id)
    ).all()
    before_ids = {row.id for row in before}
    goal = load_goal(db_session, conversation.id)
    assert goal.status == "usage_limited"

    resumed = admin_client.post(
        "/api/research/stream",
        json={
            **body,
            "question": "This must not be appended or replayed",
            "resume_checkpoint": True,
            "hidden_user_message": True,
        },
    )
    assert resumed.status_code == 200, resumed.text
    wait_for_stream_task()
    db_session.expire_all()
    after = db_session.exec(select(Message).where(Message.conversation_id == conversation.id)).all()
    assert before_ids <= {row.id for row in after}
    assert [row.content for row in after if row.role == "user"] == ["Research and save all records"]
    assert completed_writes == ["saved-record"]
    assert [row for row in inputs[1] if row["role"] == "tool"] == [
        {"role": "tool", "tool_call_id": "saved-write", "content": "record persisted"}
    ]
    assert [row["content"] for row in inputs[1] if row["role"] == "user"] == [
        "Research and save all records"
    ]
    assert states == [None, checkpoint]
    assert load_goal(db_session, conversation.id).status == "active"


def test_retry_without_saved_history_is_rejected(
    admin_client, db_session, project, admin_user, monkeypatch, session_factory
):
    install_stream_fakes(monkeypatch, session_factory)
    conversation = seed_conversation(db_session, project, admin_user)
    response = admin_client.post(
        "/api/research/stream",
        json={
            "question": "",
            "project_id": str(project.id),
            "conversation_id": str(conversation.id),
            "resume_checkpoint": True,
        },
    )
    assert response.status_code == 409, response.text
    assert (
        db_session.exec(select(Message).where(Message.conversation_id == conversation.id)).all()
        == []
    )


@pytest.mark.parametrize(
    "extra",
    [
        {},
        {"conversation_id": str(uuid.uuid4()), "attachment_asset_ids": [str(uuid.uuid4())]},
        {"conversation_id": str(uuid.uuid4()), "run_to_completion": True},
        {"conversation_id": str(uuid.uuid4()), "goal_objective": "Replace the task"},
    ],
)
def test_retry_cannot_create_a_conversation_or_replace_its_input(admin_client, project, extra):
    response = admin_client.post(
        "/api/research/stream",
        json={
            "question": "",
            "project_id": str(project.id),
            "resume_checkpoint": True,
            **extra,
        },
    )
    assert response.status_code == 422, response.text


def test_retry_cannot_read_another_owners_checkpoint(
    admin_client, db_session, project, normal_user, monkeypatch, session_factory
):
    install_stream_fakes(monkeypatch, session_factory)
    conversation = seed_conversation(db_session, project, normal_user)
    response = admin_client.post(
        "/api/research/stream",
        json={
            "question": "",
            "project_id": str(project.id),
            "conversation_id": str(conversation.id),
            "resume_checkpoint": True,
        },
    )
    assert response.status_code == 404, response.text


def test_retry_keeps_new_input_saved_after_the_previous_checkpoint(
    admin_client, db_session, project, admin_user, monkeypatch, session_factory
):
    from datetime import timedelta

    from backend.models.base import utcnow

    install_stream_fakes(monkeypatch, session_factory)
    conversation = seed_conversation(db_session, project, admin_user)
    earlier = utcnow() - timedelta(minutes=1)
    saved_history = [
        {"role": "user", "content": "Previous task"},
        {"role": "user", "content": "Steering already included"},
        {"role": "assistant", "content": "Previous task complete"},
    ]
    db_session.add(
        Message(
            tenant_id=project.tenant_id,
            conversation_id=conversation.id,
            role="assistant",
            content="Previous task complete",
            created_at=earlier,
            metadata_json={"full_messages": saved_history},
        )
    )
    db_session.add(
        Message(
            tenant_id=project.tenant_id,
            conversation_id=conversation.id,
            role="user",
            content="Steering already included",
            created_at=earlier + timedelta(seconds=1),
            metadata_json={"steering": True},
        )
    )
    db_session.add(
        Message(
            tenant_id=project.tenant_id,
            conversation_id=conversation.id,
            role="user",
            content="Late steering",
            metadata_json={"steering": True},
        )
    )
    db_session.add(
        Message(
            tenant_id=project.tenant_id,
            conversation_id=conversation.id,
            role="user",
            content="New task that failed before its first checkpoint",
        )
    )
    db_session.commit()
    received = []

    class ResumedAgent:
        def __init__(self, **_kwargs):
            self.full_messages = []
            self.total_input_tokens = self.total_output_tokens = 0

        async def run(self, messages):
            received.extend(copy.deepcopy(messages))
            self.full_messages = messages
            yield AgentEvent(type="text_final", data={"text": "Resumed new task"})
            yield AgentEvent(type="done", data={})

    monkeypatch.setattr("backend.core.agent.loop.AgentLoop", ResumedAgent)
    response = admin_client.post(
        "/api/research/stream",
        json={
            "question": "",
            "project_id": str(project.id),
            "conversation_id": str(conversation.id),
            "resume_checkpoint": True,
        },
    )
    assert response.status_code == 200, response.text
    wait_for_stream_task()
    assert received == [
        *saved_history,
        {"role": "user", "content": "Late steering"},
        {"role": "user", "content": "New task that failed before its first checkpoint"},
    ]
