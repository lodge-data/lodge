"""The hosted apps a guest may sign in to.

A guest opens only the ``guest_link`` apps an administrator granted them:
inviting a guest to an app grants it, and the guest's page adds or removes
apps. Every way in checks the grant (a sign-in link being issued or redeemed,
a password or Google sign-in, each request a session makes), so removing a
grant locks the guest out of that app at once, and the guest's Apps page
lists exactly the granted apps.

Every write function takes the caller's session and leaves the commit to the
caller, who records the audit event in the same transaction.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import exists
from sqlmodel import Session, col, select

from backend.models.access.guests import Guest, GuestAppGrant, GuestSession
from backend.modules.guests.state_guard import guest_state_write


class AppNotGranted(Exception):
    """The guest was not granted this app."""


def grant_exists(guest_id: object, app_workspace_id: object):
    """A SQL condition: the guest holds a grant for the app (for use in a WHERE)."""

    return exists().where(
        col(GuestAppGrant.guest_id) == guest_id,
        col(GuestAppGrant.app_workspace_id) == app_workspace_id,
    )


def has_app_grant(session: Session, *, guest_id: uuid.UUID, app_workspace_id: uuid.UUID) -> bool:
    return bool(session.scalar(select(grant_exists(guest_id, app_workspace_id))))


def require_app_grant(
    session: Session, *, guest_id: uuid.UUID, app_workspace_id: uuid.UUID
) -> None:
    if not has_app_grant(session, guest_id=guest_id, app_workspace_id=app_workspace_id):
        raise AppNotGranted()


def granted_app_ids(session: Session, guest_id: uuid.UUID) -> list[uuid.UUID]:
    """The guest's granted apps, oldest grant first."""

    return list(
        session.exec(
            select(GuestAppGrant.app_workspace_id)
            .where(col(GuestAppGrant.guest_id) == guest_id)
            .order_by(col(GuestAppGrant.created_at), col(GuestAppGrant.app_workspace_id))
        ).all()
    )


@guest_state_write("admin.app_grant")
def grant_app(
    session: Session, *, guest: Guest, app_workspace_id: uuid.UUID, granted_by: uuid.UUID
) -> bool:
    """Grant the app to the guest; ``False`` when they already held it."""

    if has_app_grant(session, guest_id=guest.id, app_workspace_id=app_workspace_id):
        return False
    session.add(
        GuestAppGrant(
            tenant_id=guest.tenant_id,
            guest_id=guest.id,
            app_workspace_id=app_workspace_id,
            granted_by=granted_by,
        )
    )
    session.flush()
    return True


@guest_state_write("admin.app_grant")
def remove_app(session: Session, *, guest: Guest, app_workspace_id: uuid.UUID) -> bool:
    """Take the app away and end the guest's sessions on it; ``False`` if not granted."""

    grant = session.exec(
        select(GuestAppGrant)
        .where(
            col(GuestAppGrant.guest_id) == guest.id,
            col(GuestAppGrant.app_workspace_id) == app_workspace_id,
        )
        .with_for_update()
    ).first()
    if grant is None:
        return False
    now = datetime.now(timezone.utc)
    sessions = session.exec(
        select(GuestSession)
        .where(
            col(GuestSession.guest_id) == guest.id,
            col(GuestSession.app_workspace_id) == app_workspace_id,
            col(GuestSession.revoked_at).is_(None),
        )
        .with_for_update()
    ).all()
    for row in sessions:
        row.revoked_at = now
        session.add(row)
    session.delete(grant)
    session.flush()
    return True


__all__ = [
    "AppNotGranted",
    "grant_app",
    "grant_exists",
    "granted_app_ids",
    "has_app_grant",
    "remove_app",
    "require_app_grant",
]
