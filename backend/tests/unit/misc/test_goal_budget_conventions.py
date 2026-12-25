"""Zero-as-unbounded conventions for goal token budgets."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.core.agent.goal_state import create_goal, load_goal, resume_goal
from backend.models.communications.conversations import Conversation
from backend.models.projects.projects import Project


def _conversation(db_session: Session, project: Project) -> uuid.UUID:
    conversation = Conversation(
        project_id=project.id,
        tenant_id=project.tenant_id,
        user_id=project.owner_id,
        title="goal budget conventions",
    )
    db_session.add(conversation)
    db_session.commit()
    db_session.refresh(conversation)
    return conversation.id


def test_zero_token_budget_creates_an_unbounded_goal(
    db_session: Session, project: Project
) -> None:
    """Models encode "no limit" as 0; it must mean unbounded, not an error.

    Rejecting 0 steered the agent to token_budget=1, which budget-limited
    the goal on its first accounting tick and killed every long run one
    turn in.
    """
    conversation_id = _conversation(db_session, project)
    goal = create_goal(
        db_session,
        conversation_id=conversation_id,
        objective="run the enrichment to completion",
        token_budget=0,
    )
    assert goal.token_budget is None


def test_negative_token_budget_error_names_the_unbounded_convention(
    db_session: Session, project: Project
) -> None:
    conversation_id = _conversation(db_session, project)
    with pytest.raises(ValueError, match="omit it or pass 0 for unbounded"):
        create_goal(
            db_session,
            conversation_id=conversation_id,
            objective="run the enrichment",
            token_budget=-5,
        )


def test_resume_with_zero_budget_removes_the_cap(
    db_session: Session, project: Project
) -> None:
    conversation_id = _conversation(db_session, project)
    goal = create_goal(
        db_session,
        conversation_id=conversation_id,
        objective="run the enrichment",
        token_budget=100,
    )
    goal.status = "budget_limited"
    goal.tokens_used = 7_000
    db_session.add(goal)
    db_session.commit()

    resumed = resume_goal(
        db_session,
        conversation_id=conversation_id,
        additional_token_budget=0,
    )
    assert resumed.status == "active"
    assert resumed.token_budget is None
    assert load_goal(db_session, conversation_id).token_budget is None
