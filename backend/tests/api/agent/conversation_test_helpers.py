from __future__ import annotations

import time
import uuid

import pytest
from sqlmodel import Session

from backend.core.agent.events import AgentEvent
from backend.core.embeddings.base import EmbeddingProvider
from backend.core.llm.dispatch import AgentConfig
from backend.models.access.users import User
from backend.models.communications.conversations import (
    Conversation,
    ConversationWorkspaceTab,
)
from backend.models.projects.projects import Project


def wait_for_stream_task() -> None:
    """Wait for the detached run to release the shared test database session."""
    from backend.api.research.run_manager import run_manager

    deadline = time.monotonic() + 5
    while any(not task.done() for task in tuple(run_manager._tasks)):
        if time.monotonic() >= deadline:
            pytest.fail("research stream task did not finish")
        time.sleep(0.01)


def auth_headers(user: User) -> dict[str, str]:
    import backend.core.auth.tokens as tokens

    pair = tokens.issue_token_pair(user)
    return {"Authorization": f"Bearer {pair.access_token}"}


def seed_conversation(
    session: Session,
    project: Project,
    user: User,
) -> Conversation:
    conv = Conversation(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        user_id=user.id,
        title="Test chat",
    )
    session.add(conv)
    session.commit()
    session.refresh(conv)
    return conv


def seed_workflow_automation_tab(
    session: Session,
    project: Project,
    user: User,
    definition_id: uuid.UUID,
) -> Conversation:
    """Seed a conversation with one open workflow-automation tab set active."""
    conversation = Conversation(
        id=uuid.uuid4(),
        project_id=project.id,
        user_id=user.id,
        title="Automation chat",
    )
    session.add(conversation)
    session.flush()
    tab = ConversationWorkspaceTab(
        id=uuid.uuid4(),
        conversation_id=conversation.id,
        position=0,
        workspace_kind="workflow_automation",
        workspace_id=definition_id,
    )
    session.add(tab)
    session.flush()
    conversation.active_tab_id = tab.id
    session.add(conversation)
    session.commit()
    return conversation


def install_stream_fakes(monkeypatch, session_factory) -> None:
    import backend.api.research.router as research_api

    class FakeAgentLoop:
        def __init__(self, *args, **kwargs) -> None:
            self.full_messages: list[dict] = []
            self.total_input_tokens = 0
            self.total_output_tokens = 0

        async def run(self, messages: list[dict]):
            self.full_messages = messages + [{"role": "assistant", "content": "done"}]
            yield AgentEvent(type="text", data={"text": "done"})
            yield AgentEvent(type="done", data={})

    class FakeEmbedder(EmbeddingProvider):
        """A connected search model; the fake agent loop never embeds."""

        async def embed_texts(self, texts: list[str]) -> list[list[float]]:
            return [[0.0] * 4 for _ in texts]

        async def embed_query(self, query: str) -> list[float]:
            return [0.0] * 4

        def dimension(self) -> int:
            return 4

    monkeypatch.setattr(research_api, "_embedder", FakeEmbedder())
    monkeypatch.setattr(research_api, "_vectors", object())
    monkeypatch.setattr(research_api, "_session_factory", session_factory)
    monkeypatch.setattr(
        "backend.core.llm.dispatch.get_active_agent",
        # Accepts enforce_spend_limits: the stream route resolves with the
        # spend gate off, having already asserted limits with the actor.
        lambda session, **_kwargs: AgentConfig(
            api_key="test-key",
            model="test-model",
            base_url=None,
            provider="chatgpt_codex",
            client_type="openai_compat",
            max_output_tokens=4096,
            context_window=272_000,
            supports_vision=False,
        ),
    )
    monkeypatch.setattr("backend.core.agent.loop.AgentLoop", FakeAgentLoop)

    # The run manager now buffers events to Redis. Patch its async client
    # with a fakeredis created lazily, so the connection binds to the
    # TestClient portal loop that runs the request (creating it at setup
    # time would bind it to the collection loop and raise a "different
    # event loop" error). A shared FakeServer keeps the run task and the
    # viewer on the same in-memory store.
    import fakeredis
    import fakeredis.aioredis

    import backend.api.research.run_manager as run_manager_module

    fake_server = fakeredis.FakeServer()
    holder: dict[str, object] = {}

    async def _fake_run_redis():
        client = holder.get("client")
        if client is None:
            client = fakeredis.aioredis.FakeRedis(server=fake_server, decode_responses=True)
            holder["client"] = client
        return client

    monkeypatch.setattr(run_manager_module, "get_redis", _fake_run_redis)
    monkeypatch.setattr(
        run_manager_module, "_renewal_redis", lambda: fakeredis.FakeRedis(server=fake_server)
    )
    # Active goals now hand off after every completed turn, matching Codex's
    # outer goal extension. Unit tests replace this no-op when they need to
    # assert the queued goal id; never let a TestClient request enqueue a real
    # background continuation.
    monkeypatch.setattr(
        "backend.workers.agent_goals.enqueue_agent_goal_continuation",
        lambda _goal_id: None,
    )
