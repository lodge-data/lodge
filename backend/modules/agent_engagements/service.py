"""Engagement plan service: the durable journey state the agent works.

One implementation serves the agent control tool AND the admin REST
reads. All mutations replace the JSONB lists wholesale (never in-place)
so SQLAlchemy change tracking always fires, and every mutation is
audited through ``record_event``.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy.orm.attributes import flag_modified
from sqlmodel import Session, col, select

from backend.core.ops.audit_log import record_event
from backend.models.agent_engagements import AGENT_CHOICES, AgentEngagement
from backend.models.projects.projects import Project
from backend.modules.agent_engagements.playbook import (
    GATE_KINDS,
    PLAYBOOK_VERSION,
    STAGE_STATUSES,
    seed_stages,
)


class EngagementError(ValueError):
    """Invalid engagement operation (bad stage/gate key, duplicate active)."""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


# Fail-loud growth bounds (never silent truncation): an engagement that hits
# these is misusing the plan as a log store, and the agent should be told so.
MAX_STAGE_NOTES_CHARS = 20_000
MAX_GATES = 100


def _commit_and_audit(
    session: Session,
    *,
    engagement: AgentEngagement,
    actor: Any,
    actor_id: Optional[uuid.UUID],
    event_type: str,
    details: dict[str, Any],
) -> AgentEngagement:
    engagement.updated_by = actor_id
    session.add(engagement)
    session.flush()
    record_event(
        session=session,
        event_type=event_type,
        actor=actor,
        target_type="agent_engagement",
        target_id=str(engagement.id),
        details=details,
    )
    return engagement


def create_engagement(
    session: Session,
    *,
    project: Project,
    name: str,
    goal: str,
    actor: Any,
    actor_id: Optional[uuid.UUID],
) -> AgentEngagement:
    """Start the project's engagement plan. One active plan per project -
    a second concurrent journey would fork the source of truth."""

    clean_name = name.strip()
    clean_goal = goal.strip()
    if not clean_name:
        raise EngagementError("name is required")
    if not clean_goal:
        raise EngagementError("goal is required")
    existing = session.exec(
        select(AgentEngagement)
        .where(AgentEngagement.project_id == project.id)
        .where(AgentEngagement.status == "active")
    ).first()
    if existing is not None:
        raise EngagementError(
            f"an active engagement already exists: {existing.name!r} "
            f"({existing.id}). Continue it or abandon it first."
        )
    engagement = AgentEngagement(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=clean_name,
        goal=clean_goal,
        status="active",
        stages=seed_stages(),
        gates=[],
        playbook_version=PLAYBOOK_VERSION,
        created_by=actor_id,
        updated_by=actor_id,
    )
    session.add(engagement)
    session.flush()
    record_event(
        session=session,
        event_type="agent_engagement.created",
        actor=actor,
        target_type="agent_engagement",
        target_id=str(engagement.id),
        details={"project_id": str(project.id), "name": clean_name},
    )
    return engagement


def get_engagement(
    session: Session,
    *,
    project: Project,
    engagement_id: Optional[uuid.UUID] = None,
) -> Optional[AgentEngagement]:
    """The project's engagement: by id, or its single active plan."""

    if engagement_id is not None:
        engagement = session.get(AgentEngagement, engagement_id)
        if (
            engagement is None
            or engagement.project_id != project.id
            or engagement.tenant_id != project.tenant_id
        ):
            return None
        return engagement
    return session.exec(
        select(AgentEngagement)
        .where(AgentEngagement.project_id == project.id)
        .where(AgentEngagement.tenant_id == project.tenant_id)
        .where(AgentEngagement.status == "active")
    ).first()


def list_engagements(session: Session, *, project: Project) -> list[AgentEngagement]:
    return list(
        session.exec(
            select(AgentEngagement)
            .where(AgentEngagement.project_id == project.id)
            .where(AgentEngagement.tenant_id == project.tenant_id)
            .order_by(col(AgentEngagement.created_at).desc())
        ).all()
    )


def update_stage(
    session: Session,
    *,
    engagement: AgentEngagement,
    stage_key: str,
    status: Optional[str] = None,
    notes: Optional[str] = None,
    append_notes: bool = True,
    actor: Any,
    actor_id: Optional[uuid.UUID],
) -> AgentEngagement:
    """Set a stage's status and/or notes.

    Notes APPEND by default (timestamped lines) so a resumed session can
    never wipe the prior session's verification record; pass
    ``append_notes=False`` for a deliberate rewrite.
    """

    if status is not None and status not in STAGE_STATUSES:
        raise EngagementError(f"status must be one of {STAGE_STATUSES}")
    stages = [dict(stage) for stage in engagement.stages]
    match = next((stage for stage in stages if stage.get("key") == stage_key), None)
    if match is None:
        known = [stage.get("key") for stage in stages]
        raise EngagementError(f"unknown stage {stage_key!r}; stages: {known}")
    if status is not None:
        match["status"] = status
    if notes is not None:
        note = notes.strip()
        if note:
            stamped = f"[{_now_iso()}] {note}"
            existing_notes = str(match.get("notes") or "")
            match["notes"] = f"{existing_notes}\n{stamped}".strip() if append_notes else stamped
    if len(str(match.get("notes") or "")) > MAX_STAGE_NOTES_CHARS:
        raise EngagementError(
            f"stage {stage_key!r} notes exceed {MAX_STAGE_NOTES_CHARS} chars; "
            "summarize the stage record instead of appending further"
        )
    match["updated_at"] = _now_iso()
    engagement.stages = stages
    flag_modified(engagement, "stages")
    return _commit_and_audit(
        session,
        engagement=engagement,
        actor=actor,
        actor_id=actor_id,
        event_type="agent_engagement.stage_updated",
        details={"stage": stage_key, "status": status},
    )


def park_gate(
    session: Session,
    *,
    engagement: AgentEngagement,
    gate_key: str,
    title: str,
    gate_kind: str,
    detail: str,
    actor: Any,
    actor_id: Optional[uuid.UUID],
) -> AgentEngagement:
    """Add (or refresh) an operator-consent gate on the punch list.

    Idempotent on ``gate_key``: re-parking updates the detail rather than
    duplicating the row, so a resumed session can safely re-park.
    """

    if gate_kind not in GATE_KINDS:
        raise EngagementError(f"gate_kind must be one of {GATE_KINDS}")
    clean_title = title.strip()
    clean_detail = detail.strip()
    if not gate_key.strip() or not clean_title or not clean_detail:
        raise EngagementError("gate_key, title, and detail are required")
    gates = [dict(gate) for gate in engagement.gates]
    match = next((gate for gate in gates if gate.get("key") == gate_key), None)
    if match is None:
        gates.append(
            {
                "key": gate_key,
                "title": clean_title,
                "gate_kind": gate_kind,
                "detail": clean_detail,
                "status": "open",
                "created_at": _now_iso(),
            }
        )
    else:
        match.update(
            {
                "title": clean_title,
                "gate_kind": gate_kind,
                "detail": clean_detail,
                "status": "open",
            }
        )
        match.pop("cleared_at", None)
    if len(gates) > MAX_GATES:
        raise EngagementError(
            f"engagement has more than {MAX_GATES} gates; consolidate or "
            "clear resolved gates instead of adding more"
        )
    engagement.gates = gates
    flag_modified(engagement, "gates")
    return _commit_and_audit(
        session,
        engagement=engagement,
        actor=actor,
        actor_id=actor_id,
        event_type="agent_engagement.gate_parked",
        details={"gate": gate_key, "gate_kind": gate_kind},
    )


def clear_gate(
    session: Session,
    *,
    engagement: AgentEngagement,
    gate_key: str,
    actor: Any,
    actor_id: Optional[uuid.UUID],
) -> AgentEngagement:
    gates = [dict(gate) for gate in engagement.gates]
    match = next((gate for gate in gates if gate.get("key") == gate_key), None)
    if match is None:
        known = [gate.get("key") for gate in gates]
        raise EngagementError(f"unknown gate {gate_key!r}; gates: {known}")
    # SECURITY PIN: gates are bookkeeping, never an authorization source.
    # Clearing one must not (now or ever) approve a package, merge a branch,
    # or satisfy any consent check - those live in their own systems. Do not
    # wire anything to gates[].status as a permission input.
    match["status"] = "cleared"
    match["cleared_at"] = _now_iso()
    engagement.gates = gates
    flag_modified(engagement, "gates")
    return _commit_and_audit(
        session,
        engagement=engagement,
        actor=actor,
        actor_id=actor_id,
        event_type="agent_engagement.gate_cleared",
        details={"gate": gate_key},
    )


def set_engagement_status(
    session: Session,
    *,
    engagement: AgentEngagement,
    status: str,
    actor: Any,
    actor_id: Optional[uuid.UUID],
) -> AgentEngagement:
    """Complete or abandon an engagement.

    Completion requires every stage resolved (done/skipped): the playbook's
    handover rule, enforced so 'complete' can never mean 'gave up quietly'.
    """

    if status not in ("completed", "abandoned"):
        raise EngagementError("status must be completed or abandoned")
    if status == "completed":
        unresolved = [
            stage.get("key")
            for stage in engagement.stages
            if stage.get("status") not in ("done", "skipped")
        ]
        if unresolved:
            raise EngagementError(f"cannot complete: stages not done or skipped: {unresolved}")
    engagement.status = status
    return _commit_and_audit(
        session,
        engagement=engagement,
        actor=actor,
        actor_id=actor_id,
        event_type=f"agent_engagement.{status}",
        details={"project_id": str(engagement.project_id)},
    )


def update_engagement_goal(
    session: Session,
    *,
    engagement: AgentEngagement,
    goal: str,
    actor: Any,
    actor_id: Optional[uuid.UUID],
) -> AgentEngagement:
    """Replace the goal; the previous goal stays in the audit event."""

    clean_goal = goal.strip()
    if not clean_goal:
        raise EngagementError("goal is required")
    previous = engagement.goal
    engagement.goal = clean_goal
    return _commit_and_audit(
        session,
        engagement=engagement,
        actor=actor,
        actor_id=actor_id,
        event_type="agent_engagement.goal_updated",
        details={"previous_goal": previous},
    )


def set_agent_choice(
    session: Session,
    *,
    engagement: AgentEngagement,
    agent_choice: str,
    actor: Any,
    actor_id: Optional[uuid.UUID],
) -> AgentEngagement:
    """Record which AI the person chose to drive the engagement."""

    if agent_choice not in AGENT_CHOICES:
        raise EngagementError(f"agent_choice must be one of {AGENT_CHOICES}")
    engagement.agent_choice = agent_choice
    return _commit_and_audit(
        session,
        engagement=engagement,
        actor=actor,
        actor_id=actor_id,
        event_type="agent_engagement.agent_chosen",
        details={"agent_choice": agent_choice},
    )


def engagement_read(engagement: AgentEngagement) -> dict[str, Any]:
    """Wire shape shared by the agent tool and the admin API."""

    open_gates = [gate for gate in engagement.gates if gate.get("status") == "open"]
    current = next(
        (stage for stage in engagement.stages if stage.get("status") in ("in_progress", "blocked")),
        next(
            (stage for stage in engagement.stages if stage.get("status") == "pending"),
            None,
        ),
    )
    return {
        "id": str(engagement.id),
        "project_id": str(engagement.project_id),
        "name": engagement.name,
        "goal": engagement.goal,
        "status": engagement.status,
        "playbook_version": engagement.playbook_version,
        "agent_choice": engagement.agent_choice,
        "stages": engagement.stages,
        "gates": engagement.gates,
        "open_gate_count": len(open_gates),
        "current_stage": current.get("key") if current else None,
        "created_at": engagement.created_at.isoformat() if engagement.created_at else None,
        "updated_at": engagement.updated_at.isoformat() if engagement.updated_at else None,
    }


__all__ = [
    "EngagementError",
    "clear_gate",
    "create_engagement",
    "engagement_read",
    "get_engagement",
    "list_engagements",
    "park_gate",
    "set_agent_choice",
    "set_engagement_status",
    "update_engagement_goal",
    "update_stage",
]
