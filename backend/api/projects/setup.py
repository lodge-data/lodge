"""Guided setup routes: the project's setup checklist, goal and chosen AI.

``GET`` is what the setup page and every external agent read first. It is
answered for the caller: the "agent" step is done only when the caller has
connected an AI of their own. The two ``PUT`` routes write through the
engagement service, so the goal a person types here is the same goal the agent
works from.
"""

from __future__ import annotations

import uuid
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.exc import IntegrityError

from backend.api.admin_access.common import can_review_changes
from backend.api.auth import get_current_user
from backend.api.deps import get_session, parse_actor, verify_project_capability
from backend.core.auth.actors import ActorIdentityError, parse_user_actor_id
from backend.core.auth.base import AuthUser
from backend.models.projects.projects import Project
from backend.modules.agent_engagements.service import EngagementError
from backend.modules.agent_engagements.setup_state import (
    SetupError,
    save_agent_choice,
    save_goal,
    setup_state,
)
from backend.modules.permissions.view_as.check_attention import unapproved_by_project

router = APIRouter(prefix="/projects/{project_id}/setup", tags=["setup"])

SetupStepKey = Literal["goal", "agent", "data", "first_app", "team"]
AgentChoice = Literal["built_in", "coding_agent", "chat_assistant"]


class SetupStep(BaseModel):
    key: SetupStepKey
    status: Literal["todo", "done"]
    detail: Optional[str]


class ProjectSetupState(BaseModel):
    project_id: uuid.UUID
    engagement_id: Optional[uuid.UUID]
    goal: Optional[str]
    agent_choice: Optional[AgentChoice] = Field(
        description=(
            "The project's recorded preference for which AI works on the goal. "
            "It does not complete the agent step for anyone."
        )
    )
    agent_connections: list[AgentChoice] = Field(
        description=(
            "Every kind of AI the caller has connected to this project: chat_assistant "
            "for a live Lodge MCP sign-in (Claude.ai, ChatGPT or another MCP client), "
            "coding_agent for an active API key the caller created for this project, "
            "built_in for a conversation the caller started with Lodge's built-in agent. "
            "The agent step is done when this is not empty."
        )
    )
    steps: list[SetupStep]
    complete: bool
    data_map_ready: bool = Field(
        description=(
            "True once the project's Data Map has at least one kind of item, "
            "which happens after data is added and organized. It is not a step."
        )
    )
    plan_tier: str
    seats_used: int
    seats_limit: Optional[int]
    signup_goal: Optional[str]
    pending_input_requests: int
    unapproved_access_changes: int = Field(
        description=(
            "Access changes nobody approved: people can now open records nobody accepted "
            "them opening, found by the project's persona checks. Counted only for a caller "
            "who can review and accept them (access.check and access.rules.write); 0 otherwise."
        )
    )


class SetupGoalBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    goal: str = Field(min_length=1, max_length=20_000)

    @field_validator("goal")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("goal must not be blank")
        return value.strip()


class SetupAgentBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agent_choice: AgentChoice


def _viewer_id(user: AuthUser) -> Optional[uuid.UUID]:
    """The person the checklist is answered for; None for service accounts."""

    try:
        return parse_user_actor_id(user)
    except ActorIdentityError:
        return None


def _answered(
    session, project: Project, user: AuthUser, viewer_id: Optional[uuid.UUID]
) -> ProjectSetupState:
    """The setup state for this caller, with the access changes they could approve."""
    waiting = (
        unapproved_by_project(session, [project.id]).get(project.id, 0)
        if can_review_changes(user, tenant_id=project.tenant_id)
        else 0
    )
    return ProjectSetupState(
        **setup_state(session, project=project, viewer_id=viewer_id),
        unapproved_access_changes=waiting,
    )


def _project(session, project_id: uuid.UUID) -> Project:
    project = session.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    return project


@router.get("", response_model=ProjectSetupState)
def get_project_setup(
    project_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> ProjectSetupState:
    """The setup checklist as the caller sees it, the goal, seats and open decision cards.

    The agent step is per person: it is done only when the caller has connected
    their own AI (see ``agent_connections``). A teammate's connection, or the
    project's recorded ``agent_choice``, does not complete it.
    """

    with get_session() as session:
        verify_project_capability(session, project_id, user, "agent.use")
        project = _project(session, project_id)
        return _answered(session, project, user, _viewer_id(user))


@router.put("/goal", response_model=ProjectSetupState)
def set_project_setup_goal(
    project_id: uuid.UUID,
    body: SetupGoalBody,
    user: AuthUser = Depends(get_current_user),
) -> ProjectSetupState:
    """Save what the project is for. Starts the engagement when none is active."""

    with get_session() as session:
        verify_project_capability(session, project_id, user, "agent.engagement.manage")
        actor_id = parse_actor(user)
        project = _project(session, project_id)
        try:
            save_goal(session, project=project, goal=body.goal, actor=user, actor_id=actor_id)
        except EngagementError as exc:
            session.rollback()
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except IntegrityError as exc:
            # Two first saves raced; the other one started the engagement.
            session.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="The goal was saved by someone else at the same moment. Reload and retry.",
            ) from exc
        session.commit()
        return _answered(session, project, user, actor_id)


@router.put("/agent", response_model=ProjectSetupState)
def set_project_setup_agent(
    project_id: uuid.UUID,
    body: SetupAgentBody,
    user: AuthUser = Depends(get_current_user),
) -> ProjectSetupState:
    """Record the project's preferred AI for the goal. The goal must be set first.

    This is the project's preference only. It does not complete the agent step:
    each person's step is done when they connect an AI of their own.
    """

    with get_session() as session:
        verify_project_capability(session, project_id, user, "agent.engagement.manage")
        actor_id = parse_actor(user)
        project = _project(session, project_id)
        try:
            save_agent_choice(
                session,
                project=project,
                agent_choice=body.agent_choice,
                actor=user,
                actor_id=actor_id,
            )
        except SetupError as exc:
            session.rollback()
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        session.commit()
        return _answered(session, project, user, actor_id)
