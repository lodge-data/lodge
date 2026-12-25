"""The identity a view-as request runs as.

Two halves, kept equal to what the subject would be:

* the application identity (an :class:`AuthUser`) every authorization check
  reads, confined to the viewed project;
* the database principal row security reads.

Both carry the session's own id, never the viewed person's: the governance
worker wrote the viewed person's visibility for that id (see
``visibility``), and the id matches no user, guest or membership row, so
nothing kept for one person (their chats, notifications, My files or app
state) is found. Only the project resolver answers as a real person, through
``view_as_user_id``, so their role and groups decide what they may do.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.core.auth.viewer_principal import guest_principal, user_viewer_principal
from backend.core.middleware.principal_context import AccessPrincipal
from backend.models.access.users import User, belongs_to
from backend.models.access.view_as import AccessViewSession
from backend.modules.permissions.view_as.subjects import Subject
from backend.modules.permissions.view_as.visibility import PRINCIPAL_KINDS
from backend.modules.public_apps.sources import approved_source_projects


@dataclass(frozen=True)
class ViewedPrincipal:
    user: AuthUser
    database: AccessPrincipal


def _email(row: AccessViewSession) -> str:
    return f"view-as+{row.id}@view-as.lodge.invalid"


def _member(user: User, row: AccessViewSession) -> AuthUser:
    """A real person's own authority, confined to the viewed project.

    Like ``project_user_principal`` the resolver answers as the person inside
    the project, but scopes stay those of a browser session, since the
    administrator is looking at the screens that person uses.
    """
    return AuthUser(
        user_id=str(row.id),
        email=_email(row),
        display_name=user.display_name,
        is_admin=False,
        key_owner_is_admin=user.is_admin and user.tenant_id == row.tenant_id,
        delegated_project_authority=True,
        tenant_id=row.tenant_id,
        granted_project_ids=[row.project_id],
        view_as_user_id=str(user.id),
    )


def _hypothetical_member(
    row: AccessViewSession, subject: Subject, sources: tuple[uuid.UUID, ...]
) -> AuthUser:
    return AuthUser(
        user_id=str(row.id),
        email=_email(row),
        display_name=row.label[:200],
        tenant_id=row.tenant_id,
        granted_project_ids=[row.project_id, *sources],
        view_as_role_id=subject.role_id,
        view_as_group_ids=subject.group_ids,
        viewer_publication_id=subject.publication_id,
    )


def viewed_principal(session: Session, row: AccessViewSession) -> ViewedPrincipal | None:
    """Who a session's requests run as, or ``None`` when the subject is gone."""
    subject = Subject.of(row)
    # A session for an app sees what the app's viewers see: its approved sources too.
    sources = (
        approved_source_projects(
            session,
            publication_id=subject.publication_id,
            project_id=row.project_id,
            tenant_id=row.tenant_id,
        )
        if subject.publication_id is not None
        else ()
    )
    database = AccessPrincipal(
        PRINCIPAL_KINDS[subject.kind],
        str(row.id),
        viewer_project_id=row.project_id,
        viewer_publication_id=subject.publication_id,
    )
    if subject.kind == "user":
        user = session.get(User, uuid.UUID(str(subject.subject_id)))
        if user is None or not user.is_active or not belongs_to(session, user, row.tenant_id):
            return None
        app_user = (
            user_viewer_principal(
                user_id=row.id,
                project_id=row.project_id,
                tenant_id=row.tenant_id,
                display_name=user.display_name,
                publication_id=subject.publication_id,
                source_project_ids=sources,
            )
            if subject.publication_id is not None
            else _member(user, row)
        )
        return ViewedPrincipal(app_user, database)
    if subject.kind in ("guest", "hypothetical_guest"):
        return ViewedPrincipal(
            guest_principal(
                guest_id=row.id,
                project_id=row.project_id,
                tenant_id=row.tenant_id,
                display_name=row.label,
                publication_id=subject.publication_id,
                source_project_ids=sources,
            ),
            database,
        )
    app_user = _hypothetical_member(row, subject, sources)
    if subject.publication_id is not None:
        app_user = app_user.model_copy(update={"public_app_viewer": True})
    return ViewedPrincipal(app_user, database)


__all__ = ["ViewedPrincipal", "viewed_principal"]
