"""Lodge users reading and acting in a hosted app as themselves.

An app published with ``organization`` access requires a Lodge session; other
hosted modes may exchange one optionally. The hosted page exchanges the user's
Lodge session, on a signed-in route of the same host, for a credential that
the public routes accept (see ``PublicAppViewerSession``). Reads then run as
that member, so their keys, clearances and markings decide what they see.

A credential is refused unless all of these still hold on every request: it
is live and unrevoked, it names this app and this tenant, it is presented on
the host it was issued on, and the member is active and still belongs to the
app's tenant, or is a tenantless deployment operator authorized for its project.
"""

from __future__ import annotations

import secrets
import uuid
from datetime import datetime, timedelta, timezone

from sqlmodel import Session, col, select

from backend.core.auth.confined_user import project_user_principal
from backend.core.authz.resolver import resolve_project_authz
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.models.workspaces.public_app_viewer_sessions import PublicAppViewerSession
from backend.modules.guests.sessions import digest, well_formed
from backend.modules.guests.viewer import AppViewer, viewer_subject_hash
from backend.modules.public_apps.service import PublicAppScope

SESSION_PREFIX = "lov_"
SESSION_TTL = timedelta(minutes=10)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def canonical_host(host: str | None) -> str | None:
    """The host a credential is bound to, compared exactly; ``None`` if absent."""
    if not host:
        return None
    return host.strip().lower() or None


def issue_viewer_session(
    session: Session,
    *,
    scope: PublicAppScope,
    user_id: uuid.UUID,
    host: str,
) -> tuple[str, PublicAppViewerSession]:
    """A new credential for ``user_id`` on this app and host. The caller commits.

    The caller has checked the member's Lodge session, tenant and access to
    this hosted app. Link-mode reads remain anonymous; the credential permits
    an action to authenticate the member without exposing their Lodge session.
    """
    if scope.tenant_id is None or scope.app_workspace_id is None:
        raise ValueError("organization access needs a tenant's hosted app")
    credential = SESSION_PREFIX + secrets.token_urlsafe(32)
    row = PublicAppViewerSession(
        tenant_id=scope.tenant_id,
        app_workspace_id=scope.app_workspace_id,
        user_id=user_id,
        token_hash=digest(credential),
        host=host,
        expires_at=_now() + SESSION_TTL,
    )
    session.add(row)
    session.flush()
    return credential, row


def live_session(
    session: Session, *, row_id: uuid.UUID, scope: PublicAppScope, user_id: str
) -> PublicAppViewerSession | None:
    """The still-live session a signed media capability was issued under."""
    row = session.get(PublicAppViewerSession, row_id)
    if (
        row is None
        or str(row.user_id) != user_id
        or row.tenant_id != scope.tenant_id
        or row.app_workspace_id != scope.app_workspace_id
        or row.revoked_at is not None
        or row.expires_at <= _now()
    ):
        return None
    return row


def active_member(session: Session, *, user_id: uuid.UUID, scope: PublicAppScope) -> User | None:
    """An active tenant member or authorized deployment operator; otherwise ``None``.

    The one rule for honouring a member at every step: issuing a credential,
    accepting it on a public read, and redeeming a signed media capability.
    """
    user = session.get(User, user_id)
    if user is None or not user.is_active or user.force_password_change:
        return None
    if user.tenant_id != scope.tenant_id:
        # Deployment operators have no home tenant. As on signed-in project
        # routes, only that exact system-admin account may cross the boundary;
        # tenant-bound administrators and ordinary users cannot borrow it.
        if not user.is_admin or user.tenant_id is not None:
            return None
        project = session.get(Project, scope.project_id)
        if (
            project is None
            or project.tenant_id != scope.tenant_id
            or resolve_project_authz(session, project.id, project_user_principal(user, project))
            is None
        ):
            return None
    return user


def member_viewer(
    user: User, row: PublicAppViewerSession | None, scope: PublicAppScope
) -> AppViewer:
    """The member as an app viewer; ``row`` is ``None`` only before a credential exists."""
    subject = str(user.id)
    return AppViewer(
        guest_id=None,
        display_name=user.display_name,
        email=user.email,
        is_minor=False,
        method="lodge_session",
        subject=subject,
        subject_hash=viewer_subject_hash(str(scope.publication_id), subject),
        user_id=user.id,
        session_id=row.id if row is not None else None,
        credential_expires_at=row.expires_at if row is not None else None,
    )


def organization_viewer(
    session: Session, *, scope: PublicAppScope, credential: str, host: str | None
) -> AppViewer | None:
    """The member a credential names, or ``None`` when it may not be used here."""
    bound_host = canonical_host(host)
    if bound_host is None or not well_formed(credential, SESSION_PREFIX):
        return None
    row = session.exec(
        select(PublicAppViewerSession).where(
            col(PublicAppViewerSession.token_hash) == digest(credential),
            col(PublicAppViewerSession.app_workspace_id) == scope.app_workspace_id,
            col(PublicAppViewerSession.tenant_id) == scope.tenant_id,
            col(PublicAppViewerSession.revoked_at).is_(None),
            col(PublicAppViewerSession.expires_at) > _now(),
        )
    ).first()
    if row is None or not secrets.compare_digest(row.host, bound_host):
        return None
    user = active_member(session, user_id=row.user_id, scope=scope)
    if user is None:
        return None
    return member_viewer(user, row, scope)


def revoke_member_sessions(session: Session, *, user_id: uuid.UUID) -> int:
    """End every live credential of a member when they sign out. The caller commits."""
    now = _now()
    rows = session.exec(
        select(PublicAppViewerSession).where(
            col(PublicAppViewerSession.user_id) == user_id,
            col(PublicAppViewerSession.revoked_at).is_(None),
            col(PublicAppViewerSession.expires_at) > now,
        )
    ).all()
    for row in rows:
        row.revoked_at = now
        session.add(row)
    session.flush()
    return len(rows)


__all__ = [
    "SESSION_PREFIX",
    "SESSION_TTL",
    "active_member",
    "canonical_host",
    "issue_viewer_session",
    "live_session",
    "member_viewer",
    "organization_viewer",
    "revoke_member_sessions",
]
