"""API tests for conversation mode behavior through /research/stream."""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.api.research.message_helpers import _interrupted_turn_history
from backend.core.agent.events import AgentEvent
from backend.core.agent.goal_state import load_goal
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.models.access.users import User
from backend.models.communications.conversations import Conversation, Message
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.tests.api.agent.conversation_test_helpers import (
    install_stream_fakes,
    seed_conversation,
    wait_for_stream_task,
)
from backend.tests.core.agent.agent_loop_regression_helpers import (
    FakeClient,
    RecordingTool,
    _chunk,
    _tool_call,
)

pytestmark = pytest.mark.integration


def test_interrupted_turn_keeps_replay_when_live_task_has_not_started() -> None:
    replay = [
        {"role": "user", "content": "Find every source"},
        {"role": "assistant", "content": "Complete 110-school mapping"},
        {"role": "user", "content": "Persist that full list"},
    ]

    history = _interrupted_turn_history(replay, [])

    assert history[:-1] == replay
    assert history[-1]["content"].startswith("<turn_aborted>")


def test_interrupted_turn_keeps_new_live_work_when_replay_is_present() -> None:
    replay = [{"role": "user", "content": "Persist that full list"}]
    live = [
        {"role": "system", "content": "system"},
        *replay,
        {"role": "assistant", "content": "working"},
    ]

    history = _interrupted_turn_history(replay, live)

    assert history[:-1] == live
    assert history[-1]["content"].startswith("<turn_aborted>")


class TestConversationStream:
    def test_checkpoint_immediately_queues_next_goal_turn_after_release(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
        monkeypatch,
        session_factory,
    ):
        install_stream_fakes(monkeypatch, session_factory)
        conversation = seed_conversation(db_session, project, admin_user)
        conversation_id = conversation.id
        queued: list[str] = []

        class CheckpointAgentLoop:
            def __init__(self, *args, **kwargs) -> None:
                self.full_messages: list[dict] = []
                self.total_input_tokens = 1
                self.total_output_tokens = 1
                self.total_cached_input_tokens = 0

            async def run(self, messages: list[dict]):
                self.full_messages = messages + [{"role": "assistant", "content": "checkpoint"}]
                yield AgentEvent(type="text_final", data={"text": "checkpoint"})
                yield AgentEvent(type="done", data={"checkpointed": True})

        monkeypatch.setattr("backend.core.agent.loop.AgentLoop", CheckpointAgentLoop)
        monkeypatch.setattr(
            "backend.workers.agent_goals.enqueue_agent_goal_continuation",
            lambda goal_id: queued.append(str(goal_id)),
        )

        response = admin_client.post(
            "/api/research/stream",
            json={
                "question": "Finish every record",
                "project_id": str(project.id),
                "conversation_id": str(conversation.id),
                "run_to_completion": True,
                "goal_objective": "Finish every record",
            },
        )

        assert response.status_code == 200, response.text
        deadline = time.monotonic() + 2
        while not queued and time.monotonic() < deadline:
            time.sleep(0.01)
        wait_for_stream_task()
        db_session.expire_all()
        goal = load_goal(db_session, conversation_id)
        assert goal is not None
        assert queued == [str(goal.id)]
        assert goal.continuation_count == 1

    def test_next_model_turn_receives_runtime_tool_call_lineage(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
        monkeypatch,
        session_factory,
    ):
        from backend.core.agent.loop.runner import AgentLoop as RuntimeAgentLoop

        install_stream_fakes(monkeypatch, session_factory)
        conversation = seed_conversation(db_session, project, admin_user)
        tool = RecordingTool()
        loops: list[RuntimeAgentLoop] = []
        context_kwargs: list[dict] = []

        class LineageAgentLoop(RuntimeAgentLoop):
            def __init__(self, *args, **kwargs) -> None:
                super().__init__(*args, **kwargs)
                self._client = FakeClient(
                    [
                        [
                            _chunk(
                                tool_call=_tool_call(
                                    "call-endpoint-lineage-123",
                                    "record_qda_step",
                                    '{"step": 1}',
                                )
                            )
                        ],
                        [_chunk(text="Done.")],
                    ]
                )
                loops.append(self)

        monkeypatch.setattr("backend.core.agent.loop.AgentLoop", LineageAgentLoop)

        def build_context(**kwargs):
            context_kwargs.append(kwargs)
            return [tool], []

        monkeypatch.setattr("backend.core.agent.context.build_agent_context", build_context)

        response = admin_client.post(
            "/api/research/stream",
            json={
                "question": "Research with exact call lineage",
                "project_id": str(project.id),
                "conversation_id": str(conversation.id),
            },
        )

        assert response.status_code == 200, response.text
        assert loops
        assert loops[0]._permission_mode.value == "auto"
        assert "allow_goal_creation" not in context_kwargs[0]
        requests = loops[0]._client.completions.messages_seen
        assert len(requests) == 2
        tool_message = next(message for message in requests[1] if message["role"] == "tool")
        payload = json.loads(tool_message["content"])
        assert payload["_agent_runtime"] == {
            "tool_name": "record_qda_step",
            "tool_call_id": "call-endpoint-lineage-123",
        }

    def test_stream_persists_visible_error_when_agent_returns_no_answer(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
        monkeypatch,
        session_factory,
    ):
        install_stream_fakes(monkeypatch, session_factory)
        conversation = seed_conversation(
            db_session,
            project,
            admin_user,
        )
        conversation_id = conversation.id

        class EmptyAgentLoop:
            def __init__(self, *args, **kwargs) -> None:
                self.full_messages: list[dict] = []
                self.total_input_tokens = 0
                self.total_output_tokens = 0
                self.total_cached_input_tokens = 0

            async def run(self, messages):
                self.full_messages = messages
                yield AgentEvent(type="done", data={})

        monkeypatch.setattr("backend.core.agent.loop.AgentLoop", EmptyAgentLoop)

        response = admin_client.post(
            "/api/research/stream",
            json={
                "question": "Build the ontology",
                "project_id": str(project.id),
                "conversation_id": str(conversation.id),
            },
        )

        assert response.status_code == 200, response.text
        assert "The agent finished without returning a response." in response.text
        wait_for_stream_task()
        db_session.expire_all()
        assistant = db_session.exec(
            select(Message)
            .where(
                Message.conversation_id == conversation_id,
                Message.role == "assistant",
            )
            .order_by(Message.created_at.desc())
        ).first()
        assert assistant is not None
        assert assistant.metadata_json is not None
        assert assistant.metadata_json["research_events"][-1] == {
            "type": "error",
            "message": "The agent finished without returning a response.",
            "detail": ("The run ended without a final answer or an error. Retry the message."),
        }

    def test_terminal_agent_error_blocks_goal_before_outer_handoff(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
        monkeypatch,
        session_factory,
    ):
        install_stream_fakes(monkeypatch, session_factory)
        conversation = seed_conversation(db_session, project, admin_user)
        conversation_id = conversation.id
        queued: list[str] = []

        class ErrorAgentLoop:
            def __init__(self, *args, **kwargs) -> None:
                self.full_messages: list[dict] = []
                self.total_input_tokens = 0
                self.total_output_tokens = 0
                self.total_cached_input_tokens = 0

            async def run(self, messages):
                self.full_messages = messages
                yield AgentEvent(
                    type="error",
                    data={
                        "message": "The research agent encountered an internal error.",
                        "detail": "RuntimeError: sandbox runner is unavailable",
                        "terminal_goal_status": "blocked",
                    },
                )

        monkeypatch.setattr("backend.core.agent.loop.AgentLoop", ErrorAgentLoop)
        monkeypatch.setattr(
            "backend.workers.agent_goals.enqueue_agent_goal_continuation",
            lambda goal_id: queued.append(str(goal_id)),
        )

        response = admin_client.post(
            "/api/research/stream",
            json={
                "question": "Finish the ontology",
                "project_id": str(project.id),
                "conversation_id": str(conversation.id),
                "run_to_completion": True,
                "goal_objective": "Finish the ontology",
            },
        )

        assert response.status_code == 200, response.text
        wait_for_stream_task()
        db_session.expire_all()
        goal = load_goal(db_session, conversation_id)
        assert goal is not None
        assert goal.status == "blocked"
        assert goal.terminal_reason == "RuntimeError: sandbox runner is unavailable"
        assert queued == []

    def test_stream_keeps_selected_environment_in_detached_agent_task(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
        monkeypatch,
        session_factory,
    ):
        install_stream_fakes(monkeypatch, session_factory)
        conversation = seed_conversation(
            db_session,
            project,
            admin_user,
        )
        environment = ProjectBranch(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="Chat sandbox",
            clock_at=datetime.now(timezone.utc),
        )
        db_session.add(environment)
        db_session.commit()
        db_session.refresh(environment)
        # Read before the request: its detached agent task shares this session.
        environment_id = environment.id
        observed_scopes = []
        observed_prompts = []

        class ScopedAgentLoop:
            def __init__(self, *args, **kwargs) -> None:
                self.full_messages = []
                self.total_input_tokens = 0
                self.total_output_tokens = 0
                observed_prompts.append(kwargs["system_prompt"])

            async def run(self, messages):
                observed_scopes.append(current_project_branch_id())
                self.full_messages = messages + [{"role": "assistant", "content": "done"}]
                yield AgentEvent(type="text", data={"text": "done"})
                yield AgentEvent(type="done", data={})

        monkeypatch.setattr("backend.core.agent.loop.AgentLoop", ScopedAgentLoop)

        response = admin_client.post(
            "/api/research/stream",
            json={
                "question": "Build safely",
                "project_id": str(project.id),
                "conversation_id": str(conversation.id),
                "project_branch_id": str(environment_id),
            },
        )

        assert response.status_code == 200, response.text
        wait_for_stream_task()
        assert observed_scopes == [environment_id]
        assert "PROJECT BRANCH CONTRACT" not in observed_prompts[0]
        # The project overview names the selected branch, never Main.
        assert "(branch: Chat sandbox)" in observed_prompts[0]


class TestStreamProxyHeaders:
    def test_stream_disables_proxy_buffering(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
        monkeypatch,
        session_factory,
    ):
        """The research SSE response must set X-Accel-Buffering: no so nginx
        (whose /api/ location buffers by default) forwards events live
        instead of stranding the client on a spinner — the same header
        every other SSE endpoint sets."""
        install_stream_fakes(monkeypatch, session_factory)
        conv = seed_conversation(db_session, project, admin_user)

        response = admin_client.post(
            "/api/research/stream",
            json={
                "question": "hello",
                "project_id": str(project.id),
                "conversation_id": str(conv.id),
            },
        )
        assert response.status_code == 200, response.text
        assert response.headers.get("x-accel-buffering") == "no"
        assert "text/event-stream" in response.headers.get("content-type", "")


class TestConversationFoundAcrossBranches:
    """Sending a message must not depend on which branch is checked out.

    A conversation belongs to the person, not to whichever branch was active
    when they opened it -- CONVERSATION_PLANE_TABLES exists to say exactly
    that. This route resolved it with an exact branch-scope match anyway, so
    the moment the operator moved to Main the endpoint answered "Conversation
    not found" for a conversation that plainly existed, and whose transcript
    the read routes were still happily serving.
    """

    def test_a_branch_conversation_is_reachable_from_main(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
        monkeypatch,
        session_factory,
    ):
        from backend.core.ontology.branch_scope import (
            project_branch_scope as branch_scope,
        )

        install_stream_fakes(monkeypatch, session_factory)
        branch = ProjectBranch(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="ontology-work",
            clock_at=datetime.now(timezone.utc),
        )
        db_session.add(branch)
        db_session.commit()

        with branch_scope(branch.id):
            conversation = seed_conversation(db_session, project, admin_user)
            conversation.project_branch_id = branch.id
            db_session.add(conversation)
            db_session.commit()
        conversation_id = conversation.id

        # No branch checked out: the operator is on Main.
        assert current_project_branch_id() is None

        response = admin_client.post(
            "/api/research/stream",
            json={
                "question": "keep going",
                "project_id": str(project.id),
                "conversation_id": str(conversation_id),
            },
        )

        assert response.status_code != 404, response.text
        assert response.status_code < 400, response.text
        wait_for_stream_task()
        db_session.expire_all()
        rebound = db_session.get(Conversation, conversation_id)
        assert rebound is not None
        assert rebound.project_branch_id is None

    def test_another_users_conversation_is_still_refused(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        normal_user: User,
        monkeypatch,
        session_factory,
    ):
        """Widening the branch lookup must not widen ownership."""
        install_stream_fakes(monkeypatch, session_factory)
        conversation = seed_conversation(db_session, project, normal_user)

        response = admin_client.post(
            "/api/research/stream",
            json={
                "question": "keep going",
                "project_id": str(project.id),
                "conversation_id": str(conversation.id),
            },
        )

        assert response.status_code == 404, response.text
