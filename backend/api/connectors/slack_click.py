"""Who clicked in Slack, and what Lodge may do for them.

Shared by the buttons on a message and the forms under ``/lodge``. A click grants
nothing: Lodge finds the person whose email Slack has confirmed for the clicker in the
connected workspace, and acts only with their own access.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import func
from sqlmodel import Session, col, select

from backend.api.deps import verify_project_capability
from backend.core.auth.base import AuthUser
from backend.core.connectors.providers.slack.buttons import CHOICES_READ, Choices, Pointer
from backend.core.connectors.providers.slack.writeback import bot_token, call_slack
from backend.core.connectors.writers import ConnectorWriteError, WriteContext
from backend.core.db.service_endpoints import service_endpoint_scope
from backend.core.db.session import get_session
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.access.users import User, belongs_to
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition

REFUSED = "Slack authentication failed"
ACTION = "slack.Message.create"


@dataclass(frozen=True)
class SlackCall:
    """A connection to call Slack through, and the Slack user who asked."""

    pointer: Pointer
    context: WriteContext
    slack_user: str
    person: AuthUser | None = None
    #: The date where the person is, as Slack knows their time zone.
    today: str = ""

    @property
    def branch_id(self) -> uuid.UUID | None:
        return self.pointer.branch_id

    def slack(self, method: str, body: dict[str, Any] | None = None, **params: Any) -> Any:
        """Call Slack with this connection."""
        with service_scope(self.pointer):
            token, _ = bot_token(self.context, ACTION)
            return call_slack(self.context, token, method, body, params=params or None)


@contextmanager
def service_scope(pointer: Pointer) -> Iterator[None]:
    with (
        selected_branch_scope(None),
        get_session() as session,
        service_endpoint_scope(session, "connector", pointer.connector_id),
    ):
        yield


@contextmanager
def as_person(call: SlackCall) -> Iterator[AuthUser]:
    assert call.person is not None
    with (
        tenant_scope(call.context.tenant_id),
        principal_scope(AccessPrincipal("user", call.person.user_id)),
        selected_branch_scope(call.branch_id),
    ):
        yield call.person


def identified[C: SlackCall](call: C, *, team: str | None = None) -> C:
    """The call, now for the member whose email Slack confirmed for the person who asked."""
    signed_in = call.slack("auth.test")["team_id"]
    profile = call.slack("users.info", user=call.slack_user)["user"]
    email = (profile.get("profile") or {}).get("email")
    if (
        profile.get("team_id") != signed_in
        or team not in (None, signed_in)
        or profile.get("deleted")
        or profile.get("is_bot")
        or profile.get("is_email_confirmed") is not True
        or not isinstance(email, str)
        or not email.strip()
    ):
        raise ConnectorWriteError("Slack has not confirmed your email, so Lodge cannot match you.")
    person = _member(call, func.lower(User.email) == email.strip().lower())
    return replace(call, person=person, today=_today(profile.get("tz")))


def viewing[C: SlackCall](call: C) -> C:
    """The call for the person this form was opened for, without asking Slack again."""
    viewer = call.pointer.viewer
    if viewer is None or viewer[0] != call.slack_user:
        raise HTTPException(403, REFUSED)
    return replace(call, person=_member(call, User.id == uuid.UUID(viewer[1])))


def _member(call: SlackCall, wanted: Any) -> AuthUser:
    tenant_id = call.context.tenant_id
    with service_scope(call.pointer), get_session() as session:
        matches = session.exec(select(User).where(wanted)).all()
        if (
            len(matches) != 1
            or not matches[0].is_active
            or not belongs_to(session, matches[0], tenant_id)
        ):
            raise ConnectorWriteError(
                "Your Slack email is not a member of this organization in Lodge."
            )
        person = matches[0]
        # Never an administrator, and never past this connection's project.
        return AuthUser(
            user_id=str(person.id),
            email=person.email,
            display_name=person.display_name,
            tenant_id=tenant_id,
            granted_project_ids=[call.context.project_id],
        )


def _today(zone: Any) -> str:
    try:
        return datetime.now(ZoneInfo(str(zone))).date().isoformat()
    except (KeyError, OSError, ValueError):  # no zone given, or one this machine lacks
        return datetime.now(timezone.utc).date().isoformat()


def may_act(session: Session, call: SlackCall, person: AuthUser) -> None:
    verify_project_capability(
        session, call.context.project_id, person, "operation.run.propose", detail="Not allowed"
    )
    if call.branch_id:
        may_see_branches(session, call, person)


def may_see_branches(session: Session, call: SlackCall, person: AuthUser) -> None:
    verify_project_capability(
        session, call.context.project_id, person, "branch.read", detail="Not allowed"
    )


def active_action(
    session: Session, call: SlackCall, wanted: Any
) -> OntologyOperationTypeDefinition:
    action = session.exec(
        select(OntologyOperationTypeDefinition).where(
            OntologyOperationTypeDefinition.project_id == call.context.project_id,
            OntologyOperationTypeDefinition.status == "active",
            wanted,
        )
    ).first()
    if action is None:
        raise ConnectorWriteError("This action is no longer available.")
    return action


def choices_for(session: Session, project_id: uuid.UUID) -> Choices:
    """The records of a type the person can see, by name."""

    def read(entity_type: str, typed: str) -> list[tuple[str, str]]:
        rows = session.exec(
            select(Entity.id, Entity.canonical_name)
            .where(
                Entity.project_id == project_id,
                Entity.entity_type == entity_type,
                col(Entity.archived_at).is_(None),
                col(Entity.canonical_name).icontains(typed.strip(), autoescape=True),
            )
            .order_by(func.lower(Entity.canonical_name), col(Entity.id))
            .limit(CHOICES_READ)
        ).all()
        return [(str(entity_id), name) for entity_id, name in rows]

    return read


def explained(exc: Exception) -> str:
    """Why it did not go through, in words for the person who tried."""
    detail = exc.detail if isinstance(exc, HTTPException) else str(exc)
    if isinstance(exc, HTTPException) and exc.status_code in (403, 404):
        detail = "You do not have access to do this in Lodge."
    if not isinstance(detail, str):
        detail = detail.get("message") if isinstance(detail, dict) else None
    return f"That did not go through. {detail or 'Try again, or do it in Lodge.'}"
