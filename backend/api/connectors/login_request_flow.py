"""Ask a teammate to put sources on their own login, and their answer.

The person asking needs the same authority Switch login needs. The teammate
answers with one of their own logins; the switch then runs through
``switch_to_login`` with every check Switch login applies, and the asker's
authority is checked again at that moment because it may have changed since.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException
from sqlalchemy import update
from sqlmodel import Session, col, select

from backend.api.connectors.switch_account import (
    switch_to_login,
    verify_switch_authority,
)
from backend.api.deps import parse_actor
from backend.core.auth.base import AuthUser
from backend.core.auth.project_access import stored_user_principal
from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.models.access.users import User
from backend.models.communications.notifications import (
    Notification,
    notification_event_fields,
)
from backend.models.connectors.accounts import ConnectorAccount
from backend.models.connectors.configs import ConnectorConfig
from backend.models.connectors.login_requests import ConnectorLoginRequest
from backend.modules.events.bus import build_domain_event, publish_and_persist
from backend.modules.notifications.dispatch import persist_person_owned_notifications
from backend.modules.permissions.recipients import project_principals_with_capability

#: What a teammate needs to be asked at all: signing in to a provider adds a
#: login to the project, so someone who cannot do that could not answer.
ASKABLE_CAPABILITY = "asset.write.content"


def person_name(user: User | None) -> str | None:
    if user is None:
        return None
    return user.display_name or user.email


def _principal(user: User) -> AuthUser:
    return AuthUser(
        user_id=str(user.id),
        email=user.email,
        display_name=user.display_name,
        is_admin=user.is_admin,
        tenant_id=user.tenant_id,
    )


def teammates(session: Session, project_id: uuid.UUID, asker_id: uuid.UUID) -> list[dict]:
    """Everyone who could be asked: active people who can sign in for the project."""
    ids = project_principals_with_capability(
        session, project_id=project_id, capability=ASKABLE_CAPABILITY
    )
    ids.discard(asker_id)
    if not ids:
        return []
    users = session.exec(
        select(User).where(col(User.id).in_(ids), col(User.is_active).is_(True))
    ).all()
    rows = [{"id": str(user.id), "name": person_name(user), "email": user.email} for user in users]
    return sorted(rows, key=lambda row: (row["name"] or "").lower())


def _source(session: Session, connector_id: uuid.UUID, project_id: uuid.UUID) -> ConnectorConfig:
    connector = visible_scoped_row_or_none(session, ConnectorConfig, connector_id)
    if connector is None or connector.project_id != project_id:
        raise HTTPException(status_code=404, detail="Connector not found")
    return connector


def create_requests(
    session: Session,
    *,
    asker_id: uuid.UUID,
    project_id: uuid.UUID,
    connector_ids: Iterable[uuid.UUID],
    recipient_id: uuid.UUID,
) -> list[ConnectorLoginRequest]:
    """Ask ``recipient_id`` to sign in for each source; one notification for all.

    The route has already checked the asker may change ``project_id``'s sources.
    """
    ordered = list(dict.fromkeys(connector_ids))
    if not ordered:
        raise HTTPException(status_code=422, detail="Choose at least one source.")
    if recipient_id == asker_id:
        raise HTTPException(status_code=422, detail="Choose a teammate, not yourself.")
    sources = [_source(session, connector_id, project_id) for connector_id in ordered]
    if recipient_id not in project_principals_with_capability(
        session, project_id=project_id, capability=ASKABLE_CAPABILITY
    ):
        raise HTTPException(status_code=404, detail="Teammate not found")
    recipient = session.get(User, recipient_id)
    if recipient is None or not recipient.is_active:
        raise HTTPException(status_code=404, detail="Teammate not found")
    asker = session.get(User, asker_id)
    owners = _account_owners(session, {source.account_id for source in sources})
    for connector in sources:
        if connector.account_id is not None and owners.get(connector.account_id) == recipient_id:
            raise HTTPException(
                status_code=409,
                detail=f"{connector.display_name} already uses {person_name(recipient)}'s login.",
            )
    now = datetime.now(timezone.utc)
    # Asking again replaces the open ask for that source.
    replaced = session.exec(
        select(ConnectorLoginRequest)
        .where(col(ConnectorLoginRequest.connector_id).in_(ordered))
        .where(ConnectorLoginRequest.status == "pending")
    ).all()
    for row in replaced:
        _resolve(row, "cancelled", now)
        session.add(row)
    session.flush()
    _clear_announcements(session, replaced)
    rows = [
        ConnectorLoginRequest(
            tenant_id=connector.tenant_id,
            project_id=project_id,
            connector_id=connector_id,
            connector_type=connector.connector_type,
            requested_by_user_id=asker_id,
            recipient_user_id=recipient_id,
            created_at=now,
        )
        for connector_id, connector in zip(ordered, sources, strict=True)
    ]
    session.add_all(rows)
    session.flush()
    event = publish_and_persist(
        session,
        build_domain_event(
            verb="connector.login.requested",
            actor_id=asker_id,
            project_id=project_id,
            tenant_id=sources[0].tenant_id,
            payload={
                "recipient_user_id": str(recipient_id),
                # Named here so the email digest can say who asked.
                "requested_by_name": person_name(asker),
                "sources": [
                    {
                        "request_id": str(row.id),
                        "connector_id": str(row.connector_id),
                        "name": connector.display_name,
                        "connector_type": connector.connector_type,
                    }
                    for row, connector in zip(rows, sources, strict=True)
                ],
            },
        ),
    )
    for row in rows:
        row.requested_event_id = event.id
        session.add(row)
    persist_person_owned_notifications(
        session,
        [
            {**notification_event_fields(event), "user_id": recipient_id, "delivery": delivery}
            for delivery in ("in_app", "email")
        ],
    )
    return rows


def _resolve(row: ConnectorLoginRequest, status: str, now: datetime) -> None:
    row.status = status
    row.resolved_at = now


def _account_owners(
    session: Session, account_ids: Iterable[uuid.UUID | None]
) -> dict[uuid.UUID, uuid.UUID | None]:
    """Each login's owner, for the given login ids, in one query."""
    ids = {account_id for account_id in account_ids if account_id is not None}
    if not ids:
        return {}
    rows = session.exec(
        select(ConnectorAccount.id, ConnectorAccount.owner_user_id).where(
            col(ConnectorAccount.id).in_(ids)
        )
    ).all()
    return {account_id: owner_id for account_id, owner_id in rows}


def _clear_announcements(session: Session, rows: Iterable[ConnectorLoginRequest]) -> None:
    """Mark a request's notification read once nothing it announced is open."""
    event_ids = {row.requested_event_id for row in rows if row.requested_event_id}
    if not event_ids:
        return
    still_open = set(
        session.exec(
            select(ConnectorLoginRequest.requested_event_id)
            .where(col(ConnectorLoginRequest.requested_event_id).in_(event_ids))
            .where(ConnectorLoginRequest.status == "pending")
            .distinct()
        ).all()
    )
    closed = event_ids - still_open
    if not closed:
        return
    session.execute(
        update(Notification)
        .where(col(Notification.event_id).in_(closed))
        .where(col(Notification.delivery) == "in_app")
        .where(col(Notification.read_at).is_(None))
        .values(read_at=datetime.now(timezone.utc))
    )


def _tell_asker(
    session: Session,
    row: ConnectorLoginRequest,
    *,
    actor_id: uuid.UUID,
    outcome: str,
    source_name: str,
    lost: list[str] | None = None,
) -> None:
    """Tell the asker how their request was answered.

    ``lost`` names what the source can no longer do when the teammate chose a
    login that can do less, so the asker learns it from the answer itself.
    """
    event = publish_and_persist(
        session,
        build_domain_event(
            verb="connector.login.request_resolved",
            actor_id=actor_id,
            project_id=row.project_id,
            tenant_id=row.tenant_id,
            payload={
                "request_id": str(row.id),
                "connector_id": str(row.connector_id),
                "name": source_name,
                "connector_type": row.connector_type,
                "outcome": outcome,
                "lost": list(lost or []),
            },
        ),
    )
    if row.requested_by_user_id != actor_id:
        persist_person_owned_notifications(
            session,
            [
                {
                    **notification_event_fields(event),
                    "user_id": row.requested_by_user_id,
                    "delivery": "in_app",
                }
            ],
        )


def find_request(session: Session, request_id: uuid.UUID) -> ConnectorLoginRequest:
    row = session.get(ConnectorLoginRequest, request_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Request not found")
    return row


def _require_pending(row: ConnectorLoginRequest) -> None:
    if row.status != "pending":
        raise HTTPException(status_code=409, detail="This request was already answered.")


def require_recipient(row: ConnectorLoginRequest, user_id: uuid.UUID) -> None:
    # 404, not 403: someone else's request is not theirs to know about.
    if row.recipient_user_id != user_id:
        raise HTTPException(status_code=404, detail="Request not found")


def fulfill(
    session: Session,
    row: ConnectorLoginRequest,
    *,
    recipient: AuthUser,
    account_id: uuid.UUID,
    accept_reduced_access: bool,
) -> dict:
    """Switch the source to the recipient's own login, as the asker asked.

    The route has checked ``row`` is addressed to the recipient.
    """
    _require_pending(row)
    recipient_id = parse_actor(recipient)
    account = session.get(ConnectorAccount, account_id)
    if account is None or account.owner_user_id != recipient_id:
        raise HTTPException(status_code=403, detail="Choose one of your own logins.")
    connector = visible_scoped_row_or_none(session, ConnectorConfig, row.connector_id)
    if connector is None:
        raise HTTPException(status_code=404, detail="This source was removed.")
    try:
        asker = stored_user_principal(session, row.requested_by_user_id)
        verify_switch_authority(session, connector.project_id, _principal(asker))
    except HTTPException:
        raise HTTPException(
            status_code=409,
            detail="The person who asked can no longer change this project's sources.",
        ) from None
    now = datetime.now(timezone.utc)
    if connector.account_id == account.id:
        result: dict[str, Any] = {
            "connector_id": str(row.connector_id),
            "account_id": str(account.id),
        }
    else:
        result = switch_to_login(
            session,
            connector,
            account.id,
            logical_id=row.connector_id,
            actor=recipient,
            actor_id=recipient_id,
            accept_reduced_access=accept_reduced_access,
            # Signing in from the request leaves the login waiting for a
            # source; the sources it was signed in for are what put it to use.
            activate_sign_in=True,
            audit_details={
                "login_request_id": str(row.id),
                "requested_by_user_id": str(row.requested_by_user_id),
            },
        )
    _resolve(row, "fulfilled", now)
    session.add(row)
    session.flush()
    _clear_announcements(session, [row])
    _tell_asker(
        session,
        row,
        actor_id=recipient_id,
        outcome="fulfilled",
        source_name=connector.display_name,
        lost=result.get("accepted_reduced_access"),
    )
    return result


def decline(session: Session, row: ConnectorLoginRequest, *, recipient_id: uuid.UUID) -> None:
    _require_pending(row)
    connector = visible_scoped_row_or_none(session, ConnectorConfig, row.connector_id)
    _resolve(row, "declined", datetime.now(timezone.utc))
    session.add(row)
    session.flush()
    _clear_announcements(session, [row])
    _tell_asker(
        session,
        row,
        actor_id=recipient_id,
        outcome="declined",
        source_name=connector.display_name if connector is not None else "",
    )


def cancel(session: Session, row: ConnectorLoginRequest) -> None:
    """Withdraw an open request; the route checks the caller could have sent it."""
    _require_pending(row)
    _resolve(row, "cancelled", datetime.now(timezone.utc))
    session.add(row)
    session.flush()
    _clear_announcements(session, [row])


__all__ = [
    "ASKABLE_CAPABILITY",
    "cancel",
    "create_requests",
    "decline",
    "fulfill",
    "find_request",
    "person_name",
    "require_recipient",
    "teammates",
]
