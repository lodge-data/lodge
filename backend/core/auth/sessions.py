"""Persistent auth-session bookkeeping.

Mirrors the Redis revocation state in a queryable table so users
see "where am I logged in" and admins can audit + force-logout by
row id. Each row is keyed by the SHA-256 hash of the issued refresh
token; the JWT itself is never persisted.

Wiring:
- ``record_session`` is called right after every ``issue_token_pair``
  (login / mfa verify / webauthn verify / refresh).
- ``mark_seen`` is called on every successful access-token validate
  so ``last_seen_at`` stays fresh.
- ``revoke_session_by_refresh_token`` is called on logout / refresh-
  rotation so the visible row matches the Redis blocklist.
- ``revoke_all_for_user`` is called on the admin "force-logout"
  path (and the user's own /sessions/revoke-others endpoint).
"""

from __future__ import annotations

import logging
import re
import uuid
from datetime import datetime, timezone
from typing import Optional

from sqlmodel import Session, col, select

from backend.core.auth.tokens import token_hash
from backend.models.access.sessions import AuthSession

logger = logging.getLogger(__name__)


def derive_device_label(user_agent: Optional[str]) -> str:
    """Reduce a user-agent string to a short, human-recognizable label.

    Returns "Browser on OS" when both can be guessed, "Browser" when
    only the browser is, "Unknown device" otherwise. Pure regex match —
    we don't pull in the full ua-parser dep for this.
    """
    if not user_agent:
        return "Unknown device"

    browser_patterns = [
        ("Edge", r"Edg/"),
        ("Chrome", r"Chrome/"),
        ("Firefox", r"Firefox/"),
        ("Safari", r"Version/.+Safari/"),
        ("curl", r"^curl/"),
        ("python", r"^python-requests"),
    ]
    os_patterns = [
        ("macOS", r"Mac OS X|Macintosh"),
        ("Windows", r"Windows NT"),
        ("iOS", r"iPhone|iPad"),
        ("Android", r"Android"),
        ("Linux", r"Linux"),
    ]
    browser: Optional[str] = None
    for name, pat in browser_patterns:
        if re.search(pat, user_agent):
            browser = name
            break
    os_name: Optional[str] = None
    for name, pat in os_patterns:
        if re.search(pat, user_agent):
            os_name = name
            break
    if browser and os_name:
        return f"{browser} on {os_name}"
    if browser:
        return browser
    if os_name:
        return os_name
    return "Unknown device"


def record_session(
    db: Session,
    *,
    user_id: uuid.UUID,
    refresh_token: str,
    user_agent: Optional[str],
    ip_address: Optional[str],
    auth_method: str,
) -> AuthSession:
    """Insert (or refresh) the persistent row for a freshly-issued
    refresh token.

    Idempotent on ``refresh_token_hash`` — the same hash hitting this
    helper twice (e.g., a /refresh that re-issued the same hash —
    can't happen in practice but defensive) updates the existing row's
    last_seen rather than raising IntegrityError.
    """
    hashed = token_hash(refresh_token)
    existing = db.scalar(select(AuthSession).where(col(AuthSession.refresh_token_hash) == hashed))
    now = datetime.now(timezone.utc)
    if existing is not None:
        existing.last_seen_at = now
        existing.user_agent = user_agent or existing.user_agent
        existing.ip_address = ip_address or existing.ip_address
        existing.auth_method = auth_method
        existing.revoked_at = None
        db.add(existing)
        db.commit()
        db.refresh(existing)
        return existing
    row = AuthSession(
        id=uuid.uuid4(),
        user_id=user_id,
        refresh_token_hash=hashed,
        device_label=derive_device_label(user_agent),
        ip_address=ip_address,
        user_agent=user_agent,
        auth_method=auth_method,
        created_at=now,
        last_seen_at=now,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    if auth_method != "refresh":
        _report_sign_in(db, user_id=user_id, auth_method=auth_method)
    return row


def _report_sign_in(db: Session, *, user_id: uuid.UUID, auth_method: str) -> None:
    """Report the user's first sign-in to analytics (once per user)."""

    from backend.modules.analytics import events
    from backend.modules.analytics.client import is_active

    if not is_active():
        return
    from backend.models.access.users import User

    user = db.get(User, user_id)
    if user is not None:
        events.first_login(tenant_id=user.tenant_id, user_id=user_id, auth_method=auth_method)


def mark_seen(db: Session, *, refresh_token: str) -> None:
    """Bump last_seen_at for the row matching this refresh-token's
    hash. No-op (and no error) when the row is missing — sessions
    created before persistent session bookkeeping existed don't have
    rows and shouldn't 500 a request.
    """
    hashed = token_hash(refresh_token)
    row = db.scalar(select(AuthSession).where(col(AuthSession.refresh_token_hash) == hashed))
    if row is None:
        return
    row.last_seen_at = datetime.now(timezone.utc)
    db.add(row)
    db.commit()


def list_active_for_user(db: Session, *, user_id: uuid.UUID, limit: int = 50) -> list[AuthSession]:
    """Return non-revoked sessions ordered by most-recent activity."""
    rows = db.scalars(
        select(AuthSession)
        .where(
            col(AuthSession.user_id) == user_id,
            col(AuthSession.revoked_at).is_(None),
        )
        .order_by(col(AuthSession.last_seen_at).desc())
        .limit(limit)
    ).all()
    return list(rows)


def get_session_by_id(
    db: Session, *, user_id: uuid.UUID, session_id: uuid.UUID
) -> Optional[AuthSession]:
    """Cross-user-safe lookup: filters by both id AND user_id so a
    user cannot probe another user's session-row id.
    """
    return db.scalar(
        select(AuthSession).where(
            col(AuthSession.id) == session_id,
            col(AuthSession.user_id) == user_id,
        )
    )


def revoke_session_row(db: Session, *, row: AuthSession) -> None:
    """Mark the row revoked. The caller is responsible for the
    matching Redis revocation (callers usually go through the auth
    endpoint, which already handles it)."""
    if row.revoked_at is None:
        from backend.modules.public_apps.viewer_sessions import revoke_member_sessions

        row.revoked_at = datetime.now(timezone.utc)
        db.add(row)
        # Exchanged app credentials have no source-session association. Retire
        # this user's exchanges conservatively when a native session is revoked.
        revoke_member_sessions(db, user_id=row.user_id)
        db.commit()


def revoke_session_by_refresh_token(db: Session, *, refresh_token: str) -> bool:
    """Mark revoked the row matching ``refresh_token``. Returns True
    when a row was updated."""
    hashed = token_hash(refresh_token)
    row = db.scalar(select(AuthSession).where(col(AuthSession.refresh_token_hash) == hashed))
    if row is None or row.revoked_at is not None:
        return False
    row.revoked_at = datetime.now(timezone.utc)
    db.add(row)
    db.commit()
    return True


def revoke_all_for_user(
    db: Session,
    *,
    user_id: uuid.UUID,
    except_refresh_token: Optional[str] = None,
) -> int:
    """Revoke every active session for ``user_id``. When
    ``except_refresh_token`` is supplied, that one row is preserved —
    used by the user's "log out all other devices" flow so the
    calling browser stays signed in.

    Returns the number of rows revoked.
    """
    rows = db.scalars(
        select(AuthSession).where(
            col(AuthSession.user_id) == user_id,
            col(AuthSession.revoked_at).is_(None),
        )
    ).all()
    keep_hash = token_hash(except_refresh_token) if except_refresh_token else None
    now = datetime.now(timezone.utc)
    revoked = 0
    for row in rows:
        if keep_hash is not None and row.refresh_token_hash == keep_hash:
            continue
        row.revoked_at = now
        db.add(row)
        revoked += 1
    from backend.modules.public_apps.viewer_sessions import revoke_member_sessions

    app_revoked = revoke_member_sessions(db, user_id=user_id)
    if revoked or app_revoked:
        db.commit()
    return revoked


def revoke_all_for_user_admin(db: Session, *, user_id: uuid.UUID) -> int:
    """Admin force-logout: revoke ALL sessions including the one the
    target may currently be using. The companion Redis ``revoke_all_
    sessions_for_user`` call is the caller's responsibility (the
    /admin endpoint does both).
    """
    return revoke_all_for_user(db, user_id=user_id, except_refresh_token=None)


__all__ = [
    "derive_device_label",
    "get_session_by_id",
    "list_active_for_user",
    "mark_seen",
    "record_session",
    "revoke_all_for_user",
    "revoke_all_for_user_admin",
    "revoke_session_by_refresh_token",
    "revoke_session_row",
]
