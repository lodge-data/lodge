"""Durable state transitions for conversation agent goals.

The model can propose terminal states through tools, but the host owns the
state machine, accounting, and recovery timing.
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any, Callable

from sqlalchemy import update
from sqlmodel import Session, col, select

from backend.core.agent.goal_blocking import reset_blocker_streak_after_nonblocking_turn
from backend.core.agent.goal_snapshot import load_agent_goal_state, load_goal, public_goal
from backend.core.agent.goal_wait import (
    OPERATOR_ENDED_WAIT_NOTICE,
    release_goal_wait,
)
from backend.core.ontology.branch_scope import current_project_branch_id, selected_branch_scope
from backend.models.base import utcnow
from backend.models.communications.agent_goals import ConversationAgentGoal
from backend.models.communications.conversations import Conversation
from backend.models.projects.projects import Project

MAX_GOAL_OBJECTIVE_CHARS = 4_000
MAX_GOAL_TOKEN_BUDGET = 2**63 - 1


def record_goal_artifact(
    session_factory: Callable[[], Any],
    *,
    conversation_id: uuid.UUID,
    artifact: dict[str, Any],
) -> dict[str, Any] | None:
    """Persist the latest durable artifact evidence across goal turns."""
    artifact_id = str(artifact.get("id") or "").strip()
    artifact_kind = str(artifact.get("kind") or "").strip()
    if not artifact_id or not artifact_kind:
        return load_agent_goal_state(session_factory, conversation_id)

    with session_factory() as session:
        goal = load_goal(session, conversation_id, for_update=True)
        if goal is None or goal.status not in {"active", "completion_pending"}:
            return public_goal(goal)
        current = [
            item
            for item in (goal.produced_artifacts or [])
            if not (
                str(item.get("id") or "") == artifact_id
                and str(item.get("kind") or "") == artifact_kind
            )
        ]
        current.append(dict(artifact))
        goal.produced_artifacts = current
        session.add(goal)
        session.commit()
        session.refresh(goal)
        return public_goal(goal)


def create_goal(
    session: Session,
    *,
    conversation_id: uuid.UUID,
    objective: str,
    token_budget: int | None,
) -> ConversationAgentGoal:
    objective = objective.strip()
    if not objective:
        raise ValueError("objective is required")
    if len(objective) > MAX_GOAL_OBJECTIVE_CHARS:
        raise ValueError(f"objective must be {MAX_GOAL_OBJECTIVE_CHARS:,} characters or fewer")
    # Zero is the universal encoding for "no limit", and models reach for it
    # when the schema gives them no other way to say unbounded. Rejecting it
    # steered the agent to token_budget=1, which budget-limited the goal on
    # its first accounting tick and killed every long run one turn in.
    # Zero and omission both mean unbounded.
    if token_budget == 0:
        token_budget = None
    if token_budget is not None and token_budget < 0:
        raise ValueError("token_budget must be positive; omit it or pass 0 for unbounded")
    if token_budget is not None and token_budget > MAX_GOAL_TOKEN_BUDGET:
        raise ValueError("token_budget exceeds the supported 64-bit accounting range")

    conversation = session.exec(
        select(Conversation).where(Conversation.id == conversation_id).with_for_update()
    ).first()
    if conversation is None:
        raise LookupError("Conversation not found")
    project = session.get(Project, conversation.project_id)
    if project is None:
        raise LookupError("Conversation project not found")

    goal = load_goal(session, conversation_id, for_update=True)
    if goal is not None and goal.status not in {"complete", "stopped"}:
        raise ValueError(
            "cannot create a new goal because this conversation has an unfinished goal"
        )

    now = utcnow()
    if goal is None or goal.status in {"complete", "stopped"}:
        goal = ConversationAgentGoal(
            conversation_id=conversation.id,
            project_id=conversation.project_id,
            user_id=conversation.user_id,
            tenant_id=conversation.tenant_id or project.tenant_id,
            objective=objective,
            token_budget=token_budget,
            project_branch_id=current_project_branch_id(),
            continuation_not_before=now + timedelta(minutes=2),
        )
    session.add(goal)
    session.commit()
    session.refresh(goal)
    return goal


def account_goal_usage(
    session_factory: Callable[[], Any],
    *,
    conversation_id: uuid.UUID,
    tokens: int,
    elapsed_seconds: int,
) -> dict[str, Any] | None:
    """Atomically add usage and enforce the goal's optional budget."""
    safe_tokens = max(int(tokens), 0)
    safe_seconds = max(int(elapsed_seconds), 0)
    with session_factory() as session:
        goal = load_goal(session, conversation_id, for_update=True)
        if goal is None or goal.status not in {
            "active",
            "completion_pending",
            "budget_limited",
        }:
            return public_goal(goal)
        goal.tokens_used += safe_tokens
        goal.time_used_seconds += safe_seconds
        # The wake notice has now been delivered: this accounting tick can
        # only happen inside a run that already loaded the goal snapshot.
        # Clearing it here stops a later continuation from reading a stale
        # wake as fresh news.
        goal.wake_notice = None
        if goal.token_budget is not None and goal.tokens_used >= goal.token_budget:
            goal.status = "budget_limited"
            goal.progress_message = f"Goal token budget reached after {goal.tokens_used:,} tokens."
            goal.continuation_not_before = None
        else:
            # Live-run heartbeat. The scheduler only redrives the goal after
            # this deadline passes, so a healthy run is not continuously
            # republished while a killed process becomes recoverable quickly.
            goal.continuation_not_before = utcnow() + timedelta(minutes=2)
        session.add(goal)
        session.commit()
        session.refresh(goal)
        return public_goal(goal)


def mark_goal_complete(
    session: Session,
    *,
    goal: ConversationAgentGoal,
    reason: str,
) -> ConversationAgentGoal:
    now = utcnow()
    goal.status = "complete"
    goal.terminal_reason = reason or None
    goal.progress_message = "Goal completed and verified."
    goal.completed_at = now
    goal.continuation_not_before = None
    goal.blocker_signature = None
    goal.blocker_turn_count = 0
    goal.blocker_last_turn_key = None
    session.add(goal)
    session.commit()
    session.refresh(goal)
    return goal


def mark_goal_completion_pending(
    session: Session,
    *,
    goal: ConversationAgentGoal,
    reason: str,
) -> ConversationAgentGoal:
    """Record a completion proposal without making it terminal."""
    goal.status = "completion_pending"
    goal.terminal_reason = reason
    goal.progress_message = "Completion proposed; auditing the final answer."
    goal.completed_at = None
    goal.continuation_not_before = utcnow() + timedelta(minutes=2)
    session.add(goal)
    session.commit()
    session.refresh(goal)
    return goal


def record_goal_continuation_turn(
    session_factory: Callable[[], Any],
    *,
    conversation_id: uuid.UUID,
) -> dict[str, Any] | None:
    """Advance the durable goal-turn counter before an automatic continuation."""
    with session_factory() as session:
        goal = load_goal(session, conversation_id, for_update=True)
        if goal is None or goal.status != "active":
            return public_goal(goal)
        reset_blocker_streak_after_nonblocking_turn(goal)
        goal.continuation_count += 1
        goal.continuation_not_before = utcnow() + timedelta(minutes=2)
        session.add(goal)
        session.commit()
        session.refresh(goal)
        return public_goal(goal)


def stop_active_goal(
    session: Session,
    *,
    conversation_id: uuid.UUID,
    reason: str,
) -> ConversationAgentGoal | None:
    goal = load_goal(session, conversation_id, for_update=True)
    if goal is None or goal.status not in {"active", "completion_pending", "waiting"}:
        return goal
    goal.status = "stopped"
    goal.stopped_at = utcnow()
    goal.terminal_reason = reason
    goal.progress_message = "Stopped by the operator."
    goal.continuation_not_before = None
    release_goal_wait(goal)
    session.add(goal)
    session.commit()
    session.refresh(goal)
    return goal


def resume_goal_for_user_turn(
    session: Session,
    *,
    conversation_id: uuid.UUID,
) -> ConversationAgentGoal | None:
    """Restart a user-resumable goal after the blocking condition changed."""
    goal = load_goal(session, conversation_id, for_update=True)
    if goal is None or goal.status not in {
        "blocked",
        "paused",
        "usage_limited",
        # An operator who types while the goal is parked has overtaken the
        # background job: their turn is the newer instruction, so the wait
        # ends here rather than fighting the live run for the conversation.
        "waiting",
    }:
        return goal
    release_goal_wait(goal, notice=OPERATOR_ENDED_WAIT_NOTICE)
    goal.status = "active"
    goal.blocker_signature = None
    goal.blocker_turn_count = 0
    goal.blocker_last_turn_key = None
    goal.blocked_at = None
    goal.terminal_reason = None
    goal.progress_message = "Goal resumed by the operator."
    goal.continuation_not_before = utcnow() + timedelta(minutes=2)
    session.add(goal)
    session.commit()
    session.refresh(goal)
    return goal


def resume_goal(
    session: Session,
    *,
    conversation_id: uuid.UUID,
    additional_token_budget: int | None,
) -> ConversationAgentGoal:
    """Explicitly resume a paused/blocked/limited goal."""
    goal = load_goal(session, conversation_id, for_update=True)
    if goal is None:
        raise LookupError("Conversation has no goal")
    if goal.status == "active":
        return goal
    if goal.status in {"complete", "stopped"}:
        raise ValueError(f"A {goal.status} goal cannot be resumed")
    if goal.status == "budget_limited" and additional_token_budget is None:
        raise ValueError(
            "additional_token_budget is required for a budget-limited goal; "
            "pass 0 to remove the budget entirely"
        )
    if additional_token_budget == 0:
        # Same convention as create_goal: zero lifts the cap instead of
        # topping it up, so a budget-limited goal can resume unbounded.
        goal.token_budget = None
        additional_token_budget = None
    if additional_token_budget is not None:
        if additional_token_budget < 0:
            raise ValueError(
                "additional_token_budget must be positive; pass 0 to remove the budget"
            )
        if goal.tokens_used + additional_token_budget > MAX_GOAL_TOKEN_BUDGET:
            raise ValueError(
                "additional_token_budget exceeds the supported 64-bit accounting range"
            )
        goal.token_budget = goal.tokens_used + additional_token_budget
    release_goal_wait(goal, notice=OPERATOR_ENDED_WAIT_NOTICE)
    goal.status = "active"
    goal.blocker_signature = None
    goal.blocker_turn_count = 0
    goal.blocker_last_turn_key = None
    goal.blocked_at = None
    goal.terminal_reason = None
    goal.progress_message = "Goal resumed by the operator."
    goal.continuation_not_before = utcnow()
    session.add(goal)
    session.commit()
    session.refresh(goal)
    return goal


def claim_due_goal_continuations(
    session: Session,
    *,
    limit: int = 25,
) -> list[uuid.UUID]:
    """Claim due active goals for dispatch in one scheduler transaction."""
    now = utcnow()
    candidates = session.execute(
        select(
            ConversationAgentGoal.id,
            ConversationAgentGoal.project_branch_id,
        )
        .join(
            Conversation,
            col(Conversation.id) == col(ConversationAgentGoal.conversation_id),
        )
        .where(col(ConversationAgentGoal.status).in_(("active", "completion_pending")))
        # Automation conversations are recovered by their managed-pipeline
        # run, which restores task-only tools, inputs, and output gates. The
        # chat recovery worker must never resume them with the interactive
        # tool manifest.
        .where(col(Conversation.visible_in_chat_list).is_(True))
        .where(
            (col(ConversationAgentGoal.continuation_not_before).is_(None))
            | (col(ConversationAgentGoal.continuation_not_before) <= now)
        )
        .order_by(col(ConversationAgentGoal.updated_at).asc())
        .limit(limit)
        .with_for_update(skip_locked=True)
        .execution_options(include_all_project_branches=True)
    ).all()
    claimed: list[uuid.UUID] = []
    for goal_id, project_branch_id in candidates:
        with selected_branch_scope(project_branch_id):
            goal = session.get(ConversationAgentGoal, goal_id)
            if goal is None:
                continue
            goal.continuation_count += 1
            goal.continuation_not_before = now + timedelta(minutes=2)
            session.add(goal)
            session.flush()
        claimed.append(goal_id)
    session.commit()
    return claimed


def mark_goal_usage_limited(
    session_factory: Callable[[], Any],
    *,
    conversation_id: uuid.UUID,
    reason: str,
) -> None:
    with session_factory() as session:
        session.execute(
            update(ConversationAgentGoal)
            .where(col(ConversationAgentGoal.conversation_id) == conversation_id)
            .where(col(ConversationAgentGoal.status).in_(("active", "completion_pending")))
            .values(
                status="usage_limited",
                terminal_reason=reason,
                progress_message="Goal stopped by the configured usage limit.",
                continuation_not_before=None,
                updated_at=utcnow(),
            ),
            execution_options={"synchronize_session": False},
        )
        session.commit()


def stop_goal_after_turn_error(
    session_factory: Callable[[], Any],
    *,
    conversation_id: uuid.UUID,
    status: str,
    reason: str,
) -> None:
    """Terminalize an active goal after the current agent turn hard-fails."""
    if status not in {"blocked", "usage_limited"}:
        raise ValueError(f"unsupported terminal goal status: {status}")
    progress_message = (
        "Goal stopped by the configured usage limit."
        if status == "usage_limited"
        else "Goal blocked after the agent turn failed."
    )
    with session_factory() as session:
        session.execute(
            update(ConversationAgentGoal)
            .where(col(ConversationAgentGoal.conversation_id) == conversation_id)
            .where(col(ConversationAgentGoal.status).in_(("active", "completion_pending")))
            .values(
                status=status,
                terminal_reason=reason.strip(),
                progress_message=progress_message,
                continuation_not_before=None,
                updated_at=utcnow(),
            ),
            execution_options={"synchronize_session": False},
        )
        session.commit()


def pause_goal(
    session_factory: Callable[[], Any],
    *,
    goal_id: uuid.UUID,
    reason: str,
) -> None:
    """Pause recovery until the owner explicitly returns or resumes the goal."""
    with session_factory() as session:
        goal = session.exec(
            select(ConversationAgentGoal)
            .where(ConversationAgentGoal.id == goal_id)
            .with_for_update()
        ).first()
        if goal is None or goal.status not in {"active", "completion_pending"}:
            return
        goal.status = "paused"
        goal.terminal_reason = reason.strip()
        goal.progress_message = "Goal paused."
        goal.continuation_not_before = None
        session.add(goal)
        session.commit()


def defer_goal_recovery(
    session_factory: Callable[[], Any],
    *,
    goal_id: uuid.UUID,
    message: str,
    delay: timedelta = timedelta(minutes=2),
) -> None:
    """Keep a recoverable goal active while recording an infrastructure failure."""
    with session_factory() as session:
        goal = session.exec(
            select(ConversationAgentGoal)
            .where(ConversationAgentGoal.id == goal_id)
            .with_for_update()
        ).first()
        if goal is None or goal.status not in {"active", "completion_pending"}:
            return
        goal.progress_message = message.strip()
        goal.continuation_not_before = utcnow() + delay
        session.add(goal)
        session.commit()


__all__ = [
    "MAX_GOAL_TOKEN_BUDGET",
    "account_goal_usage",
    "claim_due_goal_continuations",
    "create_goal",
    "defer_goal_recovery",
    "load_agent_goal_state",
    "load_goal",
    "mark_goal_complete",
    "mark_goal_completion_pending",
    "record_goal_artifact",
    "mark_goal_usage_limited",
    "stop_goal_after_turn_error",
    "pause_goal",
    "public_goal",
    "record_goal_continuation_turn",
    "resume_goal_for_user_turn",
    "resume_goal",
    "stop_active_goal",
]
