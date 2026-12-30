"""Starts a chat's next turn once the background work it waited for finishes."""

from __future__ import annotations

import logging
import uuid
from datetime import timedelta

import dramatiq
from fastapi import HTTPException

logger = logging.getLogger(__name__)

# Never shown or sent to the model: the turn opens with the outcome of the work
# (``background_work.wake_message``). The request model needs some question.
_CONTINUATION_MESSAGE = "Continue"

# About two days of retries, ten minutes apart, through a usage limit.
_MAX_ATTEMPTS = 300


def enqueue_agent_goal_continuation(goal_id: uuid.UUID) -> None:
    continue_agent_goal.send(str(goal_id))


def hand_over_chats(timeout: float = 30.0) -> None:
    """Cut off the chat turns this worker runs, saved and queued for the next one."""
    import backend.workers.runtime as runtime

    async def cut_off() -> None:
        from backend.api.research.stream import run_manager

        await run_manager.shutdown()

    runtime.run_on_durable_loop(cut_off, timeout)


@dramatiq.actor(queue_name="agent_goals", max_retries=0, time_limit=86_400_000)
def continue_agent_goal(goal_id: str) -> None:
    """Resume an active goal after its API-owned coroutine disappeared."""
    try:
        parsed_goal_id = uuid.UUID(goal_id)
    except ValueError:
        logger.warning("Invalid agent goal message goal_id=%r", goal_id)
        return

    import backend.workers.runtime as runtime
    from backend.api.research.stream import run_manager

    if run_manager.closing:
        # This worker is stopping. The scheduler gives the chat to the next one.
        return
    runtime.refresh_settings_overrides()
    runtime.run_durable_coroutine(
        _continue_agent_goal(parsed_goal_id, session_factory=runtime.get_session)
    )


async def _continue_agent_goal(goal_id: uuid.UUID, *, session_factory) -> None:
    from sqlalchemy import select
    from sqlmodel import col

    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.models.communications.agent_goals import ConversationAgentGoal

    with session_factory() as session:
        scope_row = session.scalars(
            select(ConversationAgentGoal)
            .where(col(ConversationAgentGoal.id) == goal_id)
            .execution_options(include_all_project_branches=True)
        ).one_or_none()
    if scope_row is None:
        return
    project_branch_id = scope_row.project_branch_id
    with selected_branch_scope(project_branch_id):
        await _continue_scoped_agent_goal(goal_id, session_factory=session_factory)


async def _continue_scoped_agent_goal(goal_id: uuid.UUID, *, session_factory) -> None:
    from backend.api.research.contracts import StreamRequest
    from backend.api.research.router import set_research_providers
    from backend.api.research.stream import (
        ResearchProviderOverride,
        _stream_research,
    )
    from backend.core.agent.goal_state import (
        defer_goal_recovery,
        pause_goal,
    )
    from backend.core.auth.base import AuthUser
    from backend.core.auth.system_admin import is_system_admin_user
    from backend.core.db.session import set_session_factory
    from backend.core.llm.dispatch import get_active_agent
    from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
    from backend.core.middleware.tenant_context import tenant_scope
    from backend.models.access.users import User
    from backend.models.communications.agent_goals import ConversationAgentGoal
    from backend.models.communications.conversations import Conversation

    with session_factory() as session:
        goal = session.get(ConversationAgentGoal, goal_id)
        if goal is None or goal.status not in {"active", "completion_pending"}:
            return
        conversation = session.get(Conversation, goal.conversation_id)
        user = session.get(User, goal.user_id)
        if conversation is None or user is None:
            defer_goal_recovery(
                session_factory,
                goal_id=goal_id,
                message="Continuation cannot resolve its conversation or owner.",
            )
            return
        if not user.is_active:
            pause_goal(
                session_factory,
                goal_id=goal_id,
                reason="Continuation paused because the goal owner is inactive.",
            )
            return
        auth_user = AuthUser(
            user_id=str(user.id),
            email=user.email,
            display_name=user.display_name,
            is_admin=user.is_admin,
            tenant_id=user.tenant_id,
            force_password_change=user.force_password_change,
        )
        principal = AccessPrincipal(
            "user", auth_user.user_id, system_admin=is_system_admin_user(auth_user)
        )
        try:
            with tenant_scope(goal.tenant_id), principal_scope(principal):
                # The model the chat uses. Pinning Codex here left every other
                # model waiting forever for work it had promised to resume.
                get_active_agent(session)
        except RuntimeError as exc:
            defer_goal_recovery(
                session_factory,
                goal_id=goal_id,
                message=f"Continuation waiting for a chat model: {exc}",
                delay=timedelta(minutes=10),
            )
            return
        request = StreamRequest(
            question=_CONTINUATION_MESSAGE,
            project_id=goal.project_id,
            conversation_id=goal.conversation_id,
            hidden_user_message=True,
            project_branch_id=goal.project_branch_id,
            # A goal continuation runs in a worker that consumes its own
            # SSE viewer; no browser is attached, so an approval prompt
            # here would stream into a void and wedge the run for the
            # full wait before timing out. Durable runs are authorised by
            # the operator arming the goal, and the transcript records
            # what was applied.
            permission_mode="auto",
        )
        tenant_id = goal.tenant_id
        attempts = goal.continuation_count

    # The API route is the canonical run path: it retains ownership,
    # cancellation, SSE progress, transcript persistence, quota checks, and
    # tool authorization. A worker consumes the viewer to keep its event loop
    # alive until the detached run reaches a terminal marker.
    import backend.workers.runtime as runtime

    pipeline = runtime.get_pipeline(session_factory)
    set_session_factory(session_factory)
    # Message helpers still use the process-global factory, which is identical
    # across worker threads. Embedding/vector clients are event-loop-bound and
    # therefore passed per run instead of written to shared globals.
    set_research_providers(None, None, session_factory)
    try:
        with tenant_scope(tenant_id), principal_scope(principal):
            response = await _stream_research(
                request,
                auth_user,
                resume_checkpoint=True,
                host_started=True,
                provider_override=ResearchProviderOverride(
                    embedder=pipeline.embedder,
                    vectors=pipeline.vectors,
                ),
            )
            async for _chunk in response.body_iterator:
                pass
    except HTTPException as exc:
        if exc.status_code == 409:
            # Another API/worker process already owns this conversation.
            return
        if exc.status_code == 429:
            # A usage limit or too many chats at once passes by itself.
            if attempts > _MAX_ATTEMPTS:
                pause_goal(session_factory, goal_id=goal_id, reason=str(exc.detail))
                return
            defer_goal_recovery(
                session_factory,
                goal_id=goal_id,
                message=f"Continuation waits for capacity: {exc.detail}",
                delay=timedelta(minutes=10),
            )
            return
        if exc.status_code in {401, 403, 404}:
            pause_goal(
                session_factory,
                goal_id=goal_id,
                reason=(
                    "Continuation paused because the owner or conversation no "
                    f"longer passes access checks: HTTP {exc.status_code}."
                ),
            )
            return
        defer_goal_recovery(
            session_factory,
            goal_id=goal_id,
            message=f"Continuation deferred after HTTP {exc.status_code}: {exc.detail}",
        )
    except Exception as exc:
        logger.exception("Agent goal %s continuation failed", goal_id)
        defer_goal_recovery(
            session_factory,
            goal_id=goal_id,
            message=f"Continuation failed: {type(exc).__name__}: {exc}",
        )


__all__ = [
    "_continue_agent_goal",
    "_continue_scoped_agent_goal",
    "continue_agent_goal",
    "enqueue_agent_goal_continuation",
]
