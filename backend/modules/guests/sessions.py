"""Lodge-issued guest sign-in: a single-use link, then a session.

An administrator invites a guest by email. To sign in, the guest either asks
the hosted app for a link, which Lodge emails to the address on file and nowhere
else, or signs in with Google, after which Lodge issues the link itself when
Google vouches for an invited address (``backend.modules.guests.google``). The
link is single use and short lived and is exchanged for a session credential
valid for that one app. Both are random secrets Lodge stores only as SHA-256
digests, so a database read cannot sign anyone in, and suspending or removing
a guest ends every session at once because each request looks the session up.

A session lasts ``guest_session_idle_days`` without use. Each use extends it,
at most once an hour, and never past ``guest_session_max_days`` from sign-in,
so a guest who opens the app daily stays signed in.

Using the link proves the guest controls the address, by mailbox or by Google,
which is what verifies a pending record link that names that address.
"""

from __future__ import annotations

import hashlib
import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Literal

from sqlalchemy import func
from sqlmodel import Session, col, select

from backend.config import settings
from backend.models.access.guests import Guest, GuestSession, GuestSignInLink
from backend.modules.guests.app_grants import (
    AppNotGranted,
    grant_exists,
    has_app_grant,
    require_app_grant,
)
from backend.modules.guests.links import verify_pending_links
from backend.modules.guests.state_guard import guest_state_write

LINK_PREFIX = "lgl_"
SESSION_PREFIX = "lgs_"
#: The longest credential accepted before any lookup.
MAX_CREDENTIAL_CHARS = 128
#: A session in use is extended only once its expiry has fallen this far behind
#: a fresh one, so steady use writes at most once an hour per session.
EXTEND_EVERY = timedelta(hours=1)

#: How a link's holder proved the address; a record link verified by using it
#: is recorded with the same method.
SignInMethod = Literal["mailbox", "identity_provider"]
#: How a session began: a link (by either method above) or the guest's own
#: password and code (``backend.modules.guests.password_sign_in``).
SessionMethod = Literal["mailbox", "identity_provider", "password"]


@dataclass(frozen=True)
class IssuedSession:
    credential: str
    #: When the session ends unless it is used before then.
    expires_at: datetime
    #: When the session ends however much it is used.
    renewable_until: datetime
    guest: Guest
    method: SessionMethod


class SignInLinkInvalid(Exception):
    """The link is unknown, used, expired, for another app or for a blocked guest."""


class SignInLinkRateLimited(Exception):
    """The guest has been sent as many links this hour as are allowed."""


def digest(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def well_formed(secret: str, prefix: str) -> bool:
    return (
        isinstance(secret, str)
        and secret.startswith(prefix)
        and len(secret) <= MAX_CREDENTIAL_CHARS
        and secret.isascii()
        and secret.replace("-", "").replace("_", "").isalnum()
    )


@guest_state_write("link.issue")
def issue_sign_in_link(
    session: Session, *, guest: Guest, app_workspace_id: uuid.UUID, method: SignInMethod
) -> tuple[str, datetime]:
    """A new single-use link secret for ``guest`` to use on one app, and when it expires.

    Only an app the guest was granted gets a link (``AppNotGranted`` otherwise).
    Emailed links are limited per hour so the page cannot flood a mailbox. A
    link issued after Google vouched for the address is sent to no one, so it
    neither counts toward nor is held by that limit.
    """

    require_app_grant(session, guest_id=guest.id, app_workspace_id=app_workspace_id)
    if method == "mailbox":
        since = _now() - timedelta(hours=1)
        sent = session.exec(
            select(func.count())
            .select_from(GuestSignInLink)
            .where(
                col(GuestSignInLink.guest_id) == guest.id,
                col(GuestSignInLink.method) == "mailbox",
                col(GuestSignInLink.created_at) > since,
            )
        ).one()
        if sent >= settings.guest_sign_in_links_per_hour:
            raise SignInLinkRateLimited()
    secret = LINK_PREFIX + secrets.token_urlsafe(32)
    expires = _now() + timedelta(minutes=settings.guest_sign_in_link_ttl_minutes)
    session.add(
        GuestSignInLink(
            tenant_id=guest.tenant_id,
            app_workspace_id=app_workspace_id,
            guest_id=guest.id,
            token_hash=digest(secret),
            expires_at=expires,
            method=method,
        )
    )
    session.flush()
    return secret, expires


@guest_state_write("link.redeem")
def redeem_sign_in_link(
    session: Session, *, secret: str, app_workspace_id: uuid.UUID
) -> IssuedSession:
    """Exchange a link for a session credential; the link cannot be used again."""

    if not well_formed(secret, LINK_PREFIX):
        raise SignInLinkInvalid()
    now = _now()
    claimed = session.exec(
        select(GuestSignInLink)
        .where(
            col(GuestSignInLink.token_hash) == digest(secret),
            col(GuestSignInLink.app_workspace_id) == app_workspace_id,
            col(GuestSignInLink.used_at).is_(None),
            col(GuestSignInLink.expires_at) > now,
        )
        .with_for_update()
    ).first()
    if claimed is None:
        raise SignInLinkInvalid()
    guest = session.get(Guest, claimed.guest_id)
    if guest is None or guest.status == "suspended" or guest.email is None:
        raise SignInLinkInvalid()
    if not has_app_grant(session, guest_id=guest.id, app_workspace_id=app_workspace_id):
        # The app was taken away after the link was sent.
        raise SignInLinkInvalid()
    claimed.used_at = now
    session.add(claimed)
    method: SignInMethod = (
        "identity_provider" if claimed.method == "identity_provider" else "mailbox"
    )
    guest.status = "active"
    guest.last_sign_in_at = now
    if verify_pending_links(session, guest, identifier=guest.email, method=method):
        guest.facts_version += 1
    session.add(guest)
    return open_session(
        session, guest=guest, app_workspace_id=app_workspace_id, method=method, now=now
    )


def open_session(
    session: Session,
    *,
    guest: Guest,
    app_workspace_id: uuid.UUID,
    method: SessionMethod,
    now: datetime,
    opened_from: GuestSession | None = None,
) -> IssuedSession:
    """A new session credential for ``guest`` on one app they were granted.

    Every session is minted here, and here the grant is required
    (``AppNotGranted``). With ``opened_from`` (a live session of the same guest,
    switching apps from their Apps page) the new session keeps that session's
    sign-in time and method and never outlives it, so a switch neither extends
    how long the guest stays signed in nor resets the limit.

    Called only from inside a reviewed sign-in write (``link.redeem``,
    ``credential.sign_in`` or ``session.open_app``), whose purpose authorizes the row.
    """

    require_app_grant(session, guest_id=guest.id, app_workspace_id=app_workspace_id)
    signed_in_at = opened_from.created_at if opened_from is not None else now
    renewable_until = signed_in_at + _max_age()
    expires = _extended_expiry(now, renewable_until)
    if opened_from is not None:
        expires = min(expires, opened_from.expires_at)
        method = opened_from.method  # type: ignore[assignment]
    credential = SESSION_PREFIX + secrets.token_urlsafe(32)
    session.add(
        GuestSession(
            tenant_id=guest.tenant_id,
            app_workspace_id=app_workspace_id,
            guest_id=guest.id,
            token_hash=digest(credential),
            expires_at=expires,
            created_at=signed_in_at,
            method=method,
        )
    )
    session.flush()
    return IssuedSession(
        credential=credential,
        expires_at=expires,
        renewable_until=renewable_until,
        guest=guest,
        method=method,
    )


def _max_age() -> timedelta:
    return timedelta(days=settings.guest_session_max_days)


def _extended_expiry(now: datetime, renewable_until: datetime) -> datetime:
    return min(now + timedelta(days=settings.guest_session_idle_days), renewable_until)


def session_for_credential(
    session: Session, *, credential: str, app_workspace_id: uuid.UUID
) -> GuestSession | None:
    """The live app-bound session behind a verified secret, never exposed to the app.

    Live means not revoked, not idle past its expiry, younger than
    ``guest_session_max_days``, and on an app the guest is still granted.
    """
    if not well_formed(credential, SESSION_PREFIX):
        return None
    now = _now()
    return session.exec(
        select(GuestSession).where(
            col(GuestSession.token_hash) == digest(credential),
            col(GuestSession.app_workspace_id) == app_workspace_id,
            col(GuestSession.revoked_at).is_(None),
            col(GuestSession.expires_at) > now,
            col(GuestSession.created_at) > now - _max_age(),
            grant_exists(GuestSession.guest_id, GuestSession.app_workspace_id),
        )
    ).first()


@guest_state_write("session.open_app")
def open_granted_app_session(
    session: Session, *, guest: Guest, from_session: GuestSession, app_workspace_id: uuid.UUID
) -> IssuedSession:
    """A session on another app the guest was granted, opened from their Apps page."""

    if guest.status != "active" or from_session.guest_id != guest.id:
        raise AppNotGranted()
    return open_session(
        session,
        guest=guest,
        app_workspace_id=app_workspace_id,
        method=from_session.method,  # type: ignore[arg-type]
        now=_now(),
        opened_from=from_session,
    )


@guest_state_write("session.extend")
def extend_session(session: Session, row: GuestSession) -> GuestSession | None:
    """Keep a session in use alive; ``None`` when it was revoked meanwhile.

    The expiry moves to ``guest_session_idle_days`` from now, capped at
    ``guest_session_max_days`` from sign-in, and only once it has fallen
    :data:`EXTEND_EVERY` behind that, so most requests write nothing. The row is
    locked and re-read before the write: a revocation that committed after the
    lookup wins, and the caller rejects the credential.
    """

    now = _now()
    extended = _extended_expiry(now, row.created_at + _max_age())
    if extended - row.expires_at < EXTEND_EVERY:
        return row
    locked = session.exec(
        select(GuestSession)
        .where(
            col(GuestSession.id) == row.id,
            col(GuestSession.revoked_at).is_(None),
            col(GuestSession.expires_at) > now,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    ).first()
    if locked is None:
        return None
    if extended > locked.expires_at:
        locked.expires_at = extended
        session.add(locked)
        session.flush()
    return locked


@guest_state_write("session.revoke")
def revoke_sessions(session: Session, guest_id: uuid.UUID, *, keep: uuid.UUID | None = None) -> int:
    """End every session of a guest but ``keep``, if given; the number ended."""

    now = _now()
    query = select(GuestSession).where(
        col(GuestSession.guest_id) == guest_id,
        col(GuestSession.revoked_at).is_(None),
        col(GuestSession.expires_at) > now,
    )
    if keep is not None:
        query = query.where(col(GuestSession.id) != keep)
    rows = session.exec(query.with_for_update()).all()
    for row in rows:
        row.revoked_at = now
        session.add(row)
    session.flush()
    return len(rows)


@guest_state_write("session.revoke")
def sign_out(session: Session, *, credential: str) -> None:
    row = session.exec(
        select(GuestSession)
        .where(col(GuestSession.token_hash) == digest(credential))
        .with_for_update()
    ).first()
    if row is not None and row.revoked_at is None:
        row.revoked_at = _now()
        session.add(row)
        session.flush()


__all__ = [
    "LINK_PREFIX",
    "SESSION_PREFIX",
    "IssuedSession",
    "SessionMethod",
    "SignInLinkInvalid",
    "SignInLinkRateLimited",
    "SignInMethod",
    "digest",
    "extend_session",
    "issue_sign_in_link",
    "open_granted_app_session",
    "open_session",
    "redeem_sign_in_link",
    "revoke_sessions",
    "session_for_credential",
    "sign_out",
    "well_formed",
]
