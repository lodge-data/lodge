"""A chat whose work outlives the turn carries on through the stream route."""

from __future__ import annotations

import asyncio

import fakeredis.aioredis
import pytest
from sqlmodel import Session, select

from backend.api.research.background_resume import resume_if_ready
from backend.core.agent.background_work import note_changed_ids
from backend.core.agent.events import AgentEvent
from backend.core.agent.goal_snapshot import load_goal
from backend.models.base import utcnow
from backend.models.communications.conversations import Message
from backend.models.connectors.ingestion_jobs import IngestionJob
from backend.tests.api.agent.conversation_test_helpers import (
    install_stream_fakes,
    seed_conversation,
    wait_for_stream_task,
)

pytestmark = pytest.mark.integration


@pytest.fixture
def job(db_session: Session, project, admin_user) -> IngestionJob:
    return IngestionJob(
        project_id=project.id,
        tenant_id=project.tenant_id,
        started_by=admin_user.id,
        job_type="connector_sync",
        status="running",
    )


@pytest.fixture
def chat(monkeypatch, session_factory, db_session, project, admin_user, job):
    """A chat whose agent starts ``job`` on its first turn, then just answers."""
    install_stream_fakes(monkeypatch, session_factory)
    conversation = seed_conversation(db_session, project, admin_user)
    seen: dict = {"inputs": [], "tools": [], "queued": [], "watched": []}
    # The watcher looks from its own thread, and every test session is this one.
    monkeypatch.setattr(
        "backend.api.research.stream.continue_after_release",
        lambda conversation_id, _factory: seen["watched"].append(conversation_id),
    )

    class Agent:
        def __init__(self, *args, tools, **kwargs) -> None:
            seen["tools"].append({tool.name() for tool in tools})
            self.full_messages: list[dict] = []
            self.total_input_tokens = self.total_output_tokens = 0

        async def run(self, messages: list[dict]):
            seen["inputs"].append([dict(message) for message in messages])
            if len(seen["inputs"]) == 1:
                job.created_at = utcnow()
                db_session.add(job)
                db_session.commit()
                note_changed_ids({"job_id": str(job.id)})
            text = f"turn {len(seen['inputs'])}"
            self.full_messages = [*messages, {"role": "assistant", "content": text}]
            yield AgentEvent(type="text_final", data={"text": text})
            yield AgentEvent(type="done", data={})

    monkeypatch.setattr("backend.core.agent.loop.AgentLoop", Agent)
    monkeypatch.setattr(
        "backend.workers.agent_goals.enqueue_agent_goal_continuation", seen["queued"].append
    )
    seen["id"] = conversation.id
    return seen


def _send(client, project, chat, question="Import the roster and build an app"):
    response = client.post(
        "/api/research/stream",
        json={
            "question": question,
            "project_id": str(project.id),
            "conversation_id": str(chat["id"]),
        },
    )
    assert response.status_code == 200, response.text
    wait_for_stream_task()
    return response


def test_the_chat_has_no_goal_tools_and_says_what_it_waits_for(admin_client, project, chat):
    response = _send(admin_client, project, chat)

    assert not {"create_goal", "get_goal", "update_goal"} & chat["tools"][0]
    assert {"await_background_work", "ask_user"} <= chat["tools"][0]
    assert '"waiting_for": "connector_import"' in response.text
    status = admin_client.get(f"/api/research/stream/{chat['id']}/active").json()
    assert status == {"active": False, "waiting_for": "connector_import"}


def test_finished_work_starts_the_next_turn_with_its_outcome(
    admin_client, db_session, project, admin_user, chat, job, session_factory, monkeypatch
):
    _send(admin_client, project, chat)
    assert chat["watched"] == [chat["id"]]
    assert resume_if_ready(chat["id"], session_factory) is True
    assert chat["queued"] == []
    job.status = "complete"
    db_session.add(job)
    db_session.commit()
    assert resume_if_ready(chat["id"], session_factory) is False
    db_session.expire_all()
    row = load_goal(db_session, chat["id"])
    assert chat["queued"] == [row.id]

    from types import SimpleNamespace

    from backend.workers.agent_goals import _continue_agent_goal

    monkeypatch.setattr(
        "backend.workers.runtime.get_pipeline",
        lambda _factory: SimpleNamespace(embedder=None, vectors=None),
    )
    # The worker runs in its own event loop, so it needs its own Redis client.
    server = fakeredis.FakeServer()
    worker_redis = fakeredis.aioredis.FakeRedis(server=server, decode_responses=True)

    async def worker_get_redis():
        return worker_redis

    monkeypatch.setattr("backend.api.research.run_manager.get_redis", worker_get_redis)
    monkeypatch.setattr(
        "backend.api.research.run_manager._renewal_redis",
        lambda: fakeredis.FakeRedis(server=server),
    )
    monkeypatch.setattr("backend.core.auth.tokens.get_redis", worker_get_redis)
    asyncio.run(_continue_agent_goal(row.id, session_factory=session_factory))

    second = chat["inputs"][1]
    assert [message["role"] for message in second] == ["user", "assistant", "user"]
    assert f"import {job.id} is complete" in second[-1]["content"]
    db_session.expire_all()
    assert load_goal(db_session, chat["id"]).status == "complete"
    # The person sees the new answer, and no message they did not write.
    transcript = db_session.exec(
        select(Message).where(Message.conversation_id == chat["id"]).order_by(Message.created_at)
    ).all()
    assert [(row.role, row.content) for row in transcript] == [
        ("user", "Import the roster and build an app"),
        ("assistant", "turn 1"),
        ("assistant", "turn 2"),
    ]


def test_stop_forgets_the_work_the_chat_waits_for(admin_client, project, chat):
    _send(admin_client, project, chat)

    assert admin_client.post(f"/api/research/stream/{chat['id']}/cancel").status_code == 202

    status = admin_client.get(f"/api/research/stream/{chat['id']}/active").json()
    assert status == {"active": False, "waiting_for": None}


@pytest.mark.parametrize(("mode", "queued"), [("auto", 1), ("approve", 0)])
def test_an_update_hands_a_running_turn_over(
    admin_client, db_session, project, chat, monkeypatch, mode, queued
):
    from backend.api.research import run_manager as rm

    class CutOff:
        def __init__(self, *args, **kwargs) -> None:
            self.full_messages: list[dict] = []
            self.total_input_tokens = self.total_output_tokens = 0

        async def run(self, messages: list[dict]):
            self.full_messages = [*messages, {"role": "assistant", "content": "Loading games"}]
            yield AgentEvent(type="tool_start", data={"tool": "query_ontology", "input": {}})
            # What a stopping server does to the turn.
            monkeypatch.setattr(rm.run_manager, "_closing", True)
            raise asyncio.CancelledError

    monkeypatch.setattr("backend.core.agent.loop.AgentLoop", CutOff)
    admin_client.post(
        "/api/research/stream",
        json={
            "question": "Build me a games app",
            "project_id": str(project.id),
            "conversation_id": str(chat["id"]),
            "permission_mode": mode,
        },
    )
    wait_for_stream_task()

    db_session.expire_all()
    assert len(chat["queued"]) == queued
    assert chat["watched"] == []
    answer = db_session.exec(
        select(Message).where(Message.conversation_id == chat["id"], Message.role == "assistant")
    ).one()
    # What it did is kept for the next turn, which sees no made-up failure.
    assert "Loading games" in str(answer.metadata_json["full_messages"])
    errors = [e for e in answer.metadata_json["research_events"] if e["type"] == "error"]
    assert [("updated" in e["message"]) for e in errors] == [True] * (1 - queued)
    status = admin_client.get(f"/api/research/stream/{chat['id']}/active").json()
    assert status["waiting_for"] == ("lodge_update" if queued else None)
