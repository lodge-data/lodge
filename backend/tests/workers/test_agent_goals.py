from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlmodel import Session

from backend.core.agent.goal_state import create_goal, load_goal
from backend.core.middleware.tenant_context import get_tenant_id
from backend.models.access.users import User
from backend.models.communications.conversations import Conversation
from backend.models.projects.projects import Project
from backend.workers.agent_goals import _continue_agent_goal


@pytest.mark.asyncio
async def test_recovery_worker_reenters_canonical_hidden_stream(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
    monkeypatch,
) -> None:
    conversation = Conversation(
        project_id=project.id,
        user_id=admin_user.id,
        title="Recover me",
    )
    db_session.add(conversation)
    db_session.commit()
    goal = create_goal(
        db_session,
        conversation_id=conversation.id,
        objective="Build every recoverable roster season",
        token_budget=None,
    )
    captured: dict = {}
    consumed: list[str] = []

    class FakeResponse:
        @property
        def body_iterator(self):
            async def chunks():
                consumed.append("started")
                yield b"event: done\ndata: {}\n\n"
                consumed.append("finished")

            return chunks()

    async def fake_stream(request, user, **_kwargs):
        captured["request"] = request
        captured["user"] = user
        captured["tenant_id"] = get_tenant_id()
        from backend.core.middleware.principal_context import get_access_principal

        captured["principal"] = get_access_principal()
        captured["resume_checkpoint"] = _kwargs.get("resume_checkpoint")
        return FakeResponse()

    monkeypatch.setattr(
        "backend.core.llm.dispatch.get_active_agent",
        lambda _session: SimpleNamespace(provider="azure_openai"),
    )
    monkeypatch.setattr(
        "backend.api.research.stream._stream_research",
        fake_stream,
    )
    monkeypatch.setattr(
        "backend.workers.runtime.get_pipeline",
        lambda _factory: SimpleNamespace(embedder=None, vectors=None),
    )

    await _continue_agent_goal(goal.id, session_factory=session_factory)

    request = captured["request"]
    assert request.conversation_id == conversation.id
    assert request.hidden_user_message is True
    assert request.project_id == project.id
    assert captured["user"].user_id == str(admin_user.id)
    assert captured["tenant_id"] == project.tenant_id
    assert captured["principal"].principal_id == str(admin_user.id)
    assert captured["principal"].system_admin is True
    assert captured["resume_checkpoint"] is True
    assert consumed == ["started", "finished"]
    assert load_goal(db_session, conversation.id).status == "active"
    assert get_tenant_id() is None


@pytest.mark.asyncio
async def test_recovery_worker_resumes_pending_completion_audit(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
    monkeypatch,
) -> None:
    conversation = Conversation(
        project_id=project.id,
        user_id=admin_user.id,
        title="Recover completion audit",
    )
    db_session.add(conversation)
    db_session.commit()
    goal = create_goal(
        db_session,
        conversation_id=conversation.id,
        objective="Import every recovered roster",
        token_budget=None,
    )
    goal.status = "completion_pending"
    db_session.add(goal)
    db_session.commit()
    consumed: list[str] = []

    class FakeResponse:
        @property
        def body_iterator(self):
            async def chunks():
                consumed.append("audited")
                yield b"event: done\ndata: {}\n\n"

            return chunks()

    monkeypatch.setattr(
        "backend.core.llm.dispatch.get_active_agent",
        lambda _session: SimpleNamespace(provider="azure_openai"),
    )
    monkeypatch.setattr(
        "backend.workers.runtime.get_pipeline",
        lambda _factory: SimpleNamespace(embedder=None, vectors=None),
    )

    async def fake_stream(*_args, **_kwargs):
        return FakeResponse()

    monkeypatch.setattr("backend.api.research.stream._stream_research", fake_stream)

    await _continue_agent_goal(goal.id, session_factory=session_factory)

    assert consumed == ["audited"]


@pytest.mark.asyncio
async def test_recovery_worker_pauses_goal_when_access_is_revoked(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
    monkeypatch,
) -> None:
    conversation = Conversation(
        project_id=project.id,
        user_id=admin_user.id,
        title="Revoked goal",
    )
    db_session.add(conversation)
    db_session.commit()
    goal = create_goal(
        db_session,
        conversation_id=conversation.id,
        objective="Continue only while authorized",
        token_budget=None,
    )

    async def denied_stream(*_args, **_kwargs):
        raise HTTPException(status_code=403, detail="Project access denied")

    monkeypatch.setattr(
        "backend.core.llm.dispatch.get_active_agent",
        lambda _session: SimpleNamespace(provider="azure_openai"),
    )
    monkeypatch.setattr(
        "backend.api.research.stream._stream_research",
        denied_stream,
    )
    monkeypatch.setattr(
        "backend.workers.runtime.get_pipeline",
        lambda _factory: SimpleNamespace(embedder=None, vectors=None),
    )

    await _continue_agent_goal(goal.id, session_factory=session_factory)

    db_session.expire_all()
    paused = load_goal(db_session, conversation.id)
    assert paused is not None
    assert paused.status == "paused"
    assert paused.continuation_not_before is None


def test_a_stopping_worker_cuts_its_chats_off_on_the_loop_they_run_on(monkeypatch) -> None:
    import threading

    from backend.api.research import run_manager as rm
    from backend.workers import runtime
    from backend.workers.agent_goals import hand_over_chats

    ran_on: list[str] = []

    async def shutdown() -> None:
        ran_on.append(threading.current_thread().name)

    async def nothing() -> None:
        return None

    monkeypatch.setattr(rm.run_manager, "shutdown", shutdown)
    monkeypatch.setattr(runtime, "_durable_loop", None)
    hand_over_chats()
    assert ran_on == []

    runtime.run_durable_coroutine(nothing())
    hand_over_chats()
    assert ran_on == ["lodge-durable-worker-loop"]
