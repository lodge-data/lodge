"""Decision card service: one implementation for the REST routes and ``ask_user``.

Creating a card publishes ``agent.input_requested`` and writes in-app
notifications to the people who can answer it. Answering or dismissing it
publishes ``agent.input_answered`` / ``agent.input_dismissed`` (keyed by the
card id, which is what a parked agent goal waits on) and marks the
announcing notifications read. Callers own the transaction.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import update
from sqlmodel import Session, col, select

from backend.core.authz.capabilities import Capability
from backend.core.ops.audit_log import record_event
from backend.models.agent_input_requests import AgentInputRequest
from backend.models.communications.notifications import (
    Notification,
    notification_event_fields,
)
from backend.models.projects.projects import Project
from backend.modules.agent_engagements.service import get_engagement
from backend.modules.agent_input_requests.answers import InputAnswerError, validate_answer
from backend.modules.agent_input_requests.schemas import ConnectRequestCreate, InputRequestCreate
from backend.modules.events.bus import build_domain_event, publish_and_persist
from backend.modules.notifications.dispatch import persist_person_owned_notifications
from backend.modules.permissions.recipients import project_principals_with_capability

INPUT_REQUESTED_VERB = "agent.input_requested"
INPUT_ANSWERED_VERB = "agent.input_answered"
INPUT_DISMISSED_VERB = "agent.input_dismissed"
#: The ``domain_events.asset_kind`` the answered/dismissed events carry, with
#: the card id in ``asset_id``; a parked goal matches on both.
INPUT_REQUEST_EVENT_ASSET_KIND = "agent_input_request"
#: Open cards a project may hold at once. A person's to-do list, not a log:
#: past this, an agent is asking faster than anyone can answer, and each card
#: also notifies every project admin.
MAX_PENDING_PER_PROJECT = 100
#: Page size ceiling for listings; callers page with ``offset``.
MAX_LIST_LIMIT = 200


#: Payload key of a card that asks a person to approve an access change set.
#: Only the access change service may create or close such a card: approval
#: applies the change, which the generic answer path must never do.
ACCESS_CHANGE_PAYLOAD_KEY = "access_change_set_id"


class InputRequestError(ValueError):
    """The card cannot be created as asked."""


class InputRequestConflict(ValueError):
    """The card is no longer pending."""


def create_input_request(
    session: Session,
    *,
    project: Project,
    draft: InputRequestCreate,
    requested_by_user_id: Optional[uuid.UUID],
    requested_by_api_key_id: Optional[uuid.UUID],
    requested_via: str,
    conversation_id: Optional[uuid.UUID],
    actor: Any,
    access_change_audit: Optional[list[str]] = None,
) -> AgentInputRequest:
    """Create a card. ``access_change_audit`` is for the access change service only:
    it may create an approval card, and its audit event joins the caller's
    transaction, with the event id appended for delivery after commit."""
    if ACCESS_CHANGE_PAYLOAD_KEY in draft.payload and access_change_audit is None:
        raise InputRequestError(
            f"payload key {ACCESS_CHANGE_PAYLOAD_KEY!r} is reserved. "
            "Draft an access change set to ask for access approval."
        )
    if count_pending(session, project=project) >= MAX_PENDING_PER_PROJECT:
        raise InputRequestError(
            f"this project already has {MAX_PENDING_PER_PROJECT} unanswered decision cards. "
            "Wait for answers, or reuse an open card, before asking more."
        )
    engagement = get_engagement(session, project=project, engagement_id=draft.engagement_id)
    if draft.engagement_id is not None and engagement is None:
        raise InputRequestError("engagement_id does not name an engagement in this project")
    row = AgentInputRequest(
        tenant_id=project.tenant_id,
        project_id=project.id,
        engagement_id=engagement.id if engagement is not None else None,
        kind=draft.kind,
        title=draft.title,
        body=draft.body,
        options=[option.model_dump(exclude_none=True) for option in draft.options],
        default_value=draft.default_value,
        connector_type=(draft.connector_type if isinstance(draft, ConnectRequestCreate) else None),
        payload=dict(draft.payload),
        status="pending",
        requested_by_user_id=requested_by_user_id,
        requested_by_api_key_id=requested_by_api_key_id,
        requested_via=requested_via,
        conversation_id=conversation_id,
    )
    session.add(row)
    session.flush()
    event = publish_and_persist(
        session,
        build_domain_event(
            verb=INPUT_REQUESTED_VERB,
            actor_id=requested_by_user_id,
            project_id=project.id,
            tenant_id=project.tenant_id,
            payload={
                "request_id": str(row.id),
                "project_id": str(project.id),
                "kind": row.kind,
                "title": row.title,
            },
        ),
    )
    row.requested_event_id = event.id
    session.add(row)
    _notify(session, project=project, event=event, requester_id=requested_by_user_id)
    _audit(
        session,
        access_change_audit,
        event_type="agent_input_request.created",
        actor=actor,
        target_id=str(row.id),
        details={"project_id": str(project.id), "kind": row.kind, "via": requested_via},
    )
    session.flush()
    return row


def _audit(
    session: Session,
    deferred: Optional[list[str]],
    *,
    event_type: str,
    actor: Any,
    target_id: str,
    details: dict[str, Any],
) -> None:
    """Commit-on-write audit, or, on the access change path, a required event in
    the caller's transaction."""
    event_id = record_event(
        session=session,
        event_type=event_type,
        actor=actor,
        target_type="agent_input_request",
        target_id=target_id,
        details=details,
        required=deferred is not None,
        defer_commit=deferred is not None,
    )
    if deferred is not None:
        assert event_id is not None
        deferred.append(event_id)


def _notify(
    session: Session,
    *,
    project: Project,
    event: Any,
    requester_id: Optional[uuid.UUID],
) -> None:
    """The people who can answer: everyone who manages the engagement, plus
    the person whose agent asked (every caller already proved ``agent.use``)."""

    recipients = project_principals_with_capability(
        session, project_id=project.id, capability=Capability.AGENT_ENGAGEMENT_MANAGE
    )
    if requester_id is not None:
        recipients.add(requester_id)
    persist_person_owned_notifications(
        session,
        [
            {
                **notification_event_fields(event),
                "id": uuid.uuid4(),
                "user_id": user_id,
                "delivery": "in_app",
            }
            for user_id in sorted(recipients)
        ],
    )


def list_input_requests(
    session: Session,
    *,
    project: Project,
    status: Optional[str] = None,
    limit: int = MAX_LIST_LIMIT,
    offset: int = 0,
) -> list[AgentInputRequest]:
    statement = select(AgentInputRequest).where(
        col(AgentInputRequest.project_id) == project.id,
        col(AgentInputRequest.tenant_id).is_not_distinct_from(project.tenant_id),
    )
    if status is not None:
        statement = statement.where(col(AgentInputRequest.status) == status)
    statement = (
        statement.order_by(col(AgentInputRequest.created_at).desc(), col(AgentInputRequest.id))
        .offset(offset)
        .limit(min(limit, MAX_LIST_LIMIT))
    )
    return list(session.exec(statement).all())


def count_pending(session: Session, *, project: Project) -> int:
    from sqlalchemy import func

    return int(
        session.exec(
            select(func.count())
            .select_from(AgentInputRequest)
            .where(
                col(AgentInputRequest.project_id) == project.id,
                col(AgentInputRequest.tenant_id).is_not_distinct_from(project.tenant_id),
                col(AgentInputRequest.status) == "pending",
            )
        ).one()
        or 0
    )


def get_input_request(
    session: Session, *, project: Project, request_id: uuid.UUID
) -> Optional[AgentInputRequest]:
    row = session.get(AgentInputRequest, request_id)
    if row is None or row.project_id != project.id or row.tenant_id != project.tenant_id:
        return None
    return row


def can_answer(capabilities: frozenset[str], row: AgentInputRequest, user_id: uuid.UUID) -> bool:
    """Engagement managers answer any card; the person whose agent asked
    answers their own."""

    return Capability.AGENT_ENGAGEMENT_MANAGE in capabilities or row.requested_by_user_id == user_id


def answer_input_request(
    session: Session,
    *,
    project: Project,
    row: AgentInputRequest,
    answer: Any,
    user_id: uuid.UUID,
    actor: Any,
    access_change_audit: Optional[list[str]] = None,
) -> AgentInputRequest:
    """Record the answer. Raises ``InputAnswerError`` or ``InputRequestConflict``."""

    _refuse_access_change(row, access_change_audit is not None)
    _lock_pending(session, row)
    normalized = validate_answer(
        session, project=project, request=row, answer=answer, user_id=user_id
    )
    return _close(
        session,
        project=project,
        row=row,
        status="answered",
        answer=normalized,
        user_id=user_id,
        actor=actor,
        access_change_audit=access_change_audit,
    )


def dismiss_input_request(
    session: Session,
    *,
    project: Project,
    row: AgentInputRequest,
    user_id: uuid.UUID,
    actor: Any,
) -> AgentInputRequest:
    _refuse_access_change(row, False)
    _lock_pending(session, row)
    return _close(
        session,
        project=project,
        row=row,
        status="dismissed",
        answer=None,
        user_id=user_id,
        actor=actor,
    )


def _refuse_access_change(row: AgentInputRequest, reserved: bool) -> None:
    if not reserved and ACCESS_CHANGE_PAYLOAD_KEY in (row.payload or {}):
        raise InputRequestConflict(
            "this card approves an access change. Approve or reject the change itself."
        )


def _lock_pending(session: Session, row: AgentInputRequest) -> None:
    """Serialize two people answering the same card at once."""

    session.refresh(row, with_for_update=True)
    if row.status != "pending":
        raise InputRequestConflict(f"this card was already {row.status}")


def _close(
    session: Session,
    *,
    project: Project,
    row: AgentInputRequest,
    status: str,
    answer: Any,
    user_id: uuid.UUID,
    actor: Any,
    access_change_audit: Optional[list[str]] = None,
) -> AgentInputRequest:
    now = datetime.now(timezone.utc)
    row.status = status
    row.answer = answer
    row.answered_by_user_id = user_id
    row.answered_at = now
    session.add(row)
    session.flush()
    publish_and_persist(
        session,
        build_domain_event(
            verb=INPUT_ANSWERED_VERB if status == "answered" else INPUT_DISMISSED_VERB,
            actor_id=user_id,
            asset_kind=INPUT_REQUEST_EVENT_ASSET_KIND,
            asset_id=row.id,
            project_id=project.id,
            tenant_id=project.tenant_id,
            payload={
                "request_id": str(row.id),
                "kind": row.kind,
                "title": row.title,
                "status": status,
                "answer": answer,
            },
        ),
    )
    if row.requested_event_id is not None:
        session.execute(
            update(Notification)
            .where(
                col(Notification.event_id) == row.requested_event_id,
                col(Notification.delivery) == "in_app",
                col(Notification.read_at).is_(None),
            )
            .values(read_at=now)
        )
    _audit(
        session,
        access_change_audit,
        event_type=f"agent_input_request.{status}",
        actor=actor,
        target_id=str(row.id),
        details={"project_id": str(project.id), "kind": row.kind},
    )
    session.flush()
    return row


def input_request_read(row: AgentInputRequest) -> dict[str, Any]:
    """Wire shape shared by the routes and the agent tool."""

    return {
        "id": str(row.id),
        "project_id": str(row.project_id),
        "engagement_id": str(row.engagement_id) if row.engagement_id else None,
        "kind": row.kind,
        "title": row.title,
        "body": row.body,
        "options": list(row.options or []),
        "default_value": row.default_value,
        "connector_type": row.connector_type,
        "payload": dict(row.payload or {}),
        "status": row.status,
        "answer": row.answer,
        "requested_by_user_id": (
            str(row.requested_by_user_id) if row.requested_by_user_id else None
        ),
        "requested_via": row.requested_via,
        "conversation_id": str(row.conversation_id) if row.conversation_id else None,
        "answered_by_user_id": (str(row.answered_by_user_id) if row.answered_by_user_id else None),
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "answered_at": row.answered_at.isoformat() if row.answered_at else None,
    }


__all__ = [
    "INPUT_ANSWERED_VERB",
    "INPUT_DISMISSED_VERB",
    "INPUT_REQUESTED_VERB",
    "INPUT_REQUEST_EVENT_ASSET_KIND",
    "InputAnswerError",
    "InputRequestConflict",
    "InputRequestError",
    "answer_input_request",
    "can_answer",
    "count_pending",
    "create_input_request",
    "dismiss_input_request",
    "get_input_request",
    "input_request_read",
    "list_input_requests",
]
