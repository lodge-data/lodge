"""Durable-goal preparation for research stream submissions."""

from __future__ import annotations

import uuid

from fastapi import HTTPException
from sqlmodel import Session

from backend.core.agent.goal_state import (
    create_goal,
    load_goal,
    resume_goal_for_user_turn,
)
from backend.core.agent.goal_wait import release_goal_wait
from backend.models.base import utcnow
from backend.models.communications.agent_goals import (
    UNFINISHED_AGENT_GOAL_STATUSES,
    ConversationAgentGoal,
)


def _stop_superseded_goal(
    session: Session,
    goal: ConversationAgentGoal | None,
) -> None:
    if goal is None or goal.status not in UNFINISHED_AGENT_GOAL_STATUSES:
        return
    release_goal_wait(goal)
    goal.status = "stopped"
    goal.stopped_at = utcnow()
    goal.terminal_reason = "superseded by a newer operator request"
    goal.progress_message = "Superseded by a newer operator request."
    goal.continuation_not_before = None
    session.add(goal)
    session.commit()


def prepare_stream_goal(
    session: Session,
    *,
    conversation_id: uuid.UUID,
    hidden_user_message: bool,
    run_to_completion: bool,
    requested_objective: str | None,
    question: str,
) -> None:
    """Mirror Codex goal ownership around an operator-submitted turn.

    Ordinary work does not infer a new goal. It also does not silently destroy
    an existing one: an active goal remains active, while an operator message
    resumes a paused/blocked/limited goal. Explicit run-to-completion requests
    create or replace goals through the durable host control.
    """
    existing_goal = load_goal(session, conversation_id, for_update=True)
    if not run_to_completion:
        if not hidden_user_message:
            resume_goal_for_user_turn(session, conversation_id=conversation_id)
        return

    objective = (requested_objective or question).strip()
    if existing_goal is None or existing_goal.status in {"complete", "stopped"}:
        try:
            create_goal(
                session,
                conversation_id=conversation_id,
                objective=objective,
                token_budget=None,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return
    if existing_goal.objective == objective:
        resumed = resume_goal_for_user_turn(session, conversation_id=conversation_id)
        if resumed is not None and resumed.status == "active":
            return

    _stop_superseded_goal(session, existing_goal)
    try:
        create_goal(
            session,
            conversation_id=conversation_id,
            objective=objective,
            token_budget=None,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


__all__ = ["prepare_stream_goal"]
