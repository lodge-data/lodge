"""Guided setup: the project's setup checklist, derived from real state.

There is no checkbox table. Each step is done when the thing it asks for
exists: an engagement with a goal, an AI the person reading the page has
connected, some data (an active connection, or a document, file, table, video or
spreadsheet), an app, a second member. Every query
is a bounded existence check or count, so the page costs one request with a
handful of small reads.

The "agent" step is the only per-person step. The engagement's
``agent_choice`` is the project's recorded preference; it never completes the
step, because one person connecting Claude does not connect their teammates.
"""

from __future__ import annotations

import uuid
from typing import Any, Optional

from sqlalchemy import func, or_
from sqlmodel import Session, col, select

from backend.config import settings
from backend.models.access.self_serve_signups import SelfServeSignup
from backend.models.agent_engagements import AgentEngagement
from backend.models.connectors.configs import ConnectorConfig
from backend.models.knowledge.entities import OntologySchema
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.models.tenants.tenants import Tenant
from backend.models.workspaces.app import AppWorkspace
from backend.modules.agent_engagements.agent_connections import connected_agents, exists_any
from backend.modules.agent_engagements.service import (
    create_engagement,
    get_engagement,
    set_agent_choice,
    update_engagement_goal,
    update_stage,
)
from backend.modules.agent_input_requests.service import count_pending
from backend.modules.assets.registry import get_kind
from backend.modules.assets.types import AssetKind
from backend.modules.tenants.limits import tenant_seat_usage
from backend.modules.tenants.settings import parse_settings

SETUP_ENGAGEMENT_NAME = "Project setup"
SETUP_STEP_KEYS = ("goal", "agent", "data", "first_app", "team")


class SetupError(ValueError):
    """The setup change cannot be made in the project's current state."""


def _has_entity_type(session: Session, project: Project) -> bool:
    if exists_any(
        session,
        select(EntityTypeDefinition.id).where(col(EntityTypeDefinition.project_id) == project.id),
    ):
        return True
    # Project-local types in the legacy JSONB schema count too: the effective
    # ontology merges them (``effective_ontology``), so the step must agree.
    local = session.exec(
        select(OntologySchema.entity_types).where(col(OntologySchema.project_id) == project.id)
    ).first()
    return any(
        isinstance(entry, dict) and isinstance(entry.get("name"), str) for entry in local or []
    )


# Library kinds that hold a person's data. Apps, recipes and other built
# things are not data, so they do not complete the step.
DATA_ASSET_KINDS = (
    AssetKind.DOCUMENT,
    AssetKind.FILE,
    AssetKind.DATATABLE,
    AssetKind.VIDEO,
    AssetKind.SPREADSHEET_WORKSPACE,
)


def _live_rows(model: Any, project_id: uuid.UUID):
    """Rows of ``model`` in the project that are not archived or deleted."""

    query = select(model.id).where(col(model.project_id) == project_id)
    for column in ("archived_at", "deleted_at"):
        if hasattr(model, column):
            query = query.where(col(getattr(model, column)).is_(None))
    return query


def _has_data(session: Session, project: Project) -> bool:
    """Data arrives by any route: a connection, or a document, file, table,
    video or spreadsheet added to the Library by the person or their AI. One
    round trip: the setup state is read on every project open."""

    sources = [select(ConnectorConfig.id).where(
        col(ConnectorConfig.project_id) == project.id, col(ConnectorConfig.status) == "active"
    )]
    sources += [_live_rows(get_kind(kind).model_loader(), project.id) for kind in DATA_ASSET_KINDS]
    return bool(session.exec(select(or_(*(query.exists() for query in sources)))).one())


def _member_count(session: Session, project: Project) -> int:
    others = (
        select(func.count())
        .select_from(ProjectMember)
        .where(col(ProjectMember.project_id) == project.id)
    )
    if project.owner_id is not None:
        others = others.where(col(ProjectMember.user_id) != project.owner_id)
    count = int(session.exec(others).one() or 0)
    return count + (1 if project.owner_id is not None else 0)


def _signup_goal(session: Session, project: Project) -> Optional[str]:
    """What the person told Lodge they wanted when they signed up: the signup
    that created this project, else the latest one for its tenant."""

    clauses = [col(SelfServeSignup.project_id) == project.id]
    if project.tenant_id is not None:
        clauses.append(col(SelfServeSignup.tenant_id) == project.tenant_id)
    row = session.exec(
        select(SelfServeSignup.intended_workflow)
        .where(or_(*clauses))
        .order_by(
            (col(SelfServeSignup.project_id) == project.id).desc(),
            col(SelfServeSignup.created_at).desc(),
        )
        .limit(1)
    ).first()
    return row.strip() if isinstance(row, str) and row.strip() else None


def _plan_tier(session: Session, project: Project) -> str:
    if project.tenant_id is not None:
        tenant = session.get(Tenant, project.tenant_id)
        if tenant is not None:
            try:
                tier = parse_settings(tenant.settings_json).plan_tier
            except ValueError:
                tier = None
            if tier is not None:
                return tier
    return settings.deployment_plan


def _step(key: str, done: bool, detail: Optional[str]) -> dict[str, Any]:
    return {"key": key, "status": "done" if done else "todo", "detail": detail}


def _agent_detail(connections: list[str], agent_choice: Optional[str]) -> Optional[str]:
    """The connected AI to name on the step: the project's preferred one when
    the person has it, else the first they have."""

    if agent_choice in connections:
        return agent_choice
    return connections[0] if connections else None


def setup_state(
    session: Session, *, project: Project, viewer_id: Optional[uuid.UUID]
) -> dict[str, Any]:
    """The checklist as ``viewer_id`` sees it. ``None`` is a caller that is not
    a person, which has connected no AI of its own."""

    engagement = get_engagement(session, project=project)
    goal = engagement.goal if engagement is not None and engagement.goal.strip() else None
    agent_choice = engagement.agent_choice if engagement is not None else None
    agent_connections = connected_agents(session, project=project, user_id=viewer_id)
    has_data = _has_data(session, project)
    has_app = exists_any(
        session,
        select(AppWorkspace.id).where(
            col(AppWorkspace.project_id) == project.id, col(AppWorkspace.archived_at).is_(None)
        ),
    )
    members = _member_count(session, project)
    seats_used, seats_limit = tenant_seat_usage(session, project.tenant_id)
    steps = [
        _step("goal", goal is not None, goal),
        _step("agent", bool(agent_connections), _agent_detail(agent_connections, agent_choice)),
        _step("data", has_data, None),
        _step("first_app", has_app, None),
        _step("team", members >= 2, f"{members} member{'s' if members != 1 else ''}"),
    ]
    return {
        "project_id": str(project.id),
        "engagement_id": str(engagement.id) if engagement is not None else None,
        "goal": goal,
        "agent_choice": agent_choice,
        "agent_connections": agent_connections,
        "steps": steps,
        "complete": all(step["status"] == "done" for step in steps),
        "data_map_ready": _has_entity_type(session, project),
        "plan_tier": _plan_tier(session, project),
        "seats_used": seats_used,
        "seats_limit": seats_limit,
        "signup_goal": _signup_goal(session, project),
        "pending_input_requests": count_pending(session, project=project),
    }


def save_goal(
    session: Session,
    *,
    project: Project,
    goal: str,
    actor: Any,
    actor_id: Optional[uuid.UUID],
) -> AgentEngagement:
    """Start the project's engagement with this goal, or change its goal.

    The goal is also appended to the intake stage notes, so an agent that
    resumes from the plan sees what the person asked for in their words.
    """

    engagement = get_engagement(session, project=project)
    if engagement is None:
        engagement = create_engagement(
            session,
            project=project,
            name=SETUP_ENGAGEMENT_NAME,
            goal=goal,
            actor=actor,
            actor_id=actor_id,
        )
    elif engagement.goal != goal.strip():
        engagement = update_engagement_goal(
            session, engagement=engagement, goal=goal, actor=actor, actor_id=actor_id
        )
    else:
        return engagement
    return update_stage(
        session,
        engagement=engagement,
        stage_key="intake",
        notes=f"Goal from the person: {goal.strip()}",
        actor=actor,
        actor_id=actor_id,
    )


def save_agent_choice(
    session: Session,
    *,
    project: Project,
    agent_choice: str,
    actor: Any,
    actor_id: Optional[uuid.UUID],
) -> AgentEngagement:
    engagement = get_engagement(session, project=project)
    if engagement is None:
        raise SetupError("Set the project goal first, then choose the AI that works on it.")
    return set_agent_choice(
        session, engagement=engagement, agent_choice=agent_choice, actor=actor, actor_id=actor_id
    )


__all__ = [
    "SETUP_ENGAGEMENT_NAME",
    "SETUP_STEP_KEYS",
    "SetupError",
    "save_agent_choice",
    "save_goal",
    "setup_state",
]
