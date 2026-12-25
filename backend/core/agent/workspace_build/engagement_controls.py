"""``control_engagement`` build control: the agent's engagement plan driver.

Routes the durable data-to-deliverable journey state (create/read the
plan, advance stages, park/clear operator gates, fetch the playbook)
through the engagement service. Admin-scoped like the other build
controls: an engagement mutates the project's whole build surface.
"""

from __future__ import annotations

import uuid
from typing import Any

from backend.core.agent.project_capabilities import project_capabilities_or_none
from backend.core.auth.actors import parse_user_actor_id
from backend.core.auth.base import AuthUser
from backend.models.projects.projects import Project
from backend.modules.agent_engagements.playbook import PLAYBOOK, PLAYBOOK_VERSION
from backend.modules.agent_engagements.service import (
    EngagementError,
    clear_gate,
    create_engagement,
    engagement_read,
    get_engagement,
    list_engagements,
    park_gate,
    set_engagement_status,
    update_stage,
)

_ACTIONS = (
    "start_engagement",
    "get_engagement",
    "list_engagements",
    "get_playbook",
    "update_stage",
    "park_gate",
    "clear_gate",
    "complete_engagement",
    "abandon_engagement",
)


def run_engagement_control(
    *,
    session_factory,
    project_id: uuid.UUID,
    auth_user: AuthUser | None,
    tool_input: dict[str, Any],
) -> dict[str, Any]:
    if auth_user is None:
        return {"error": "control_engagement requires an admin user"}
    payload = tool_input.get("payload") or {}
    if not isinstance(payload, dict):
        return {"error": "payload must be an object"}
    action = str(payload.get("action") or "")
    if action not in _ACTIONS:
        return {"error": f"action must be one of {list(_ACTIONS)}"}

    actor_id = parse_user_actor_id(auth_user)
    with session_factory() as session:
        if (
            project_capabilities_or_none(session, project_id, auth_user, "agent.engagement.manage")
            is None
        ):
            return {"error": "You do not have permission to control the engagement in this project"}

        if action == "get_playbook":
            # The playbook is code, not state - but it still sits behind the
            # same admin gate as every other action for a consistent posture.
            return {
                "render_hint": "engagement_playbook",
                "playbook_version": PLAYBOOK_VERSION,
                "playbook": PLAYBOOK,
            }

        project = session.get(Project, project_id)
        if project is None:
            return {"error": "Project not found"}

        try:
            if action == "start_engagement":
                engagement = create_engagement(
                    session,
                    project=project,
                    name=str(payload.get("name") or ""),
                    goal=str(payload.get("goal") or ""),
                    actor=auth_user,
                    actor_id=actor_id,
                )
                session.commit()
                session.refresh(engagement)
                return {
                    "render_hint": "engagement_plan",
                    "engagement": engagement_read(engagement),
                    "next": (
                        "Fetch the playbook (action='get_playbook') and work the "
                        "stages in order, recording verification in stage notes."
                    ),
                }

            if action == "list_engagements":
                return {
                    "render_hint": "engagement_list",
                    "engagements": [
                        engagement_read(engagement)
                        for engagement in list_engagements(session, project=project)
                    ],
                }

            maybe_engagement = get_engagement(
                session,
                project=project,
                engagement_id=_optional_uuid(payload.get("engagement_id")),
            )
            if maybe_engagement is None:
                return {
                    "error": (
                        "No engagement found. Start one with action="
                        "'start_engagement' (name, goal), or pass engagement_id."
                    )
                }
            engagement = maybe_engagement

            if action == "get_engagement":
                return {
                    "render_hint": "engagement_plan",
                    "engagement": engagement_read(engagement),
                }

            if action == "update_stage":
                engagement = update_stage(
                    session,
                    engagement=engagement,
                    stage_key=str(payload.get("stage_key") or ""),
                    status=_optional_str(payload.get("status")),
                    notes=_optional_str(payload.get("notes")),
                    append_notes=payload.get("append_notes", True) is not False,
                    actor=auth_user,
                    actor_id=actor_id,
                )
            elif action == "park_gate":
                engagement = park_gate(
                    session,
                    engagement=engagement,
                    gate_key=str(payload.get("gate_key") or ""),
                    title=str(payload.get("title") or ""),
                    gate_kind=str(payload.get("gate_kind") or ""),
                    detail=str(payload.get("detail") or ""),
                    actor=auth_user,
                    actor_id=actor_id,
                )
            elif action == "clear_gate":
                engagement = clear_gate(
                    session,
                    engagement=engagement,
                    gate_key=str(payload.get("gate_key") or ""),
                    actor=auth_user,
                    actor_id=actor_id,
                )
            elif action in ("complete_engagement", "abandon_engagement"):
                engagement = set_engagement_status(
                    session,
                    engagement=engagement,
                    status="completed" if action == "complete_engagement" else "abandoned",
                    actor=auth_user,
                    actor_id=actor_id,
                )
            session.commit()
            session.refresh(engagement)
            return {
                "render_hint": "engagement_plan",
                "engagement": engagement_read(engagement),
            }
        except EngagementError as exc:
            session.rollback()
            return {"error": str(exc)}


def _optional_uuid(value: Any) -> uuid.UUID | None:
    if value in (None, ""):
        return None
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError):
        return None


def _optional_str(value: Any) -> str | None:
    if value is None:
        return None
    return str(value)


__all__ = ["run_engagement_control"]
