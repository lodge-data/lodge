"""The principal row-level security reads for an authenticated caller.

Most callers read as themselves, and the database finds their projects from
membership. A viewer of a published app and a person inside a view-as session
hold no membership in the project they read. Their authority is the
publication or the session, so the database principal carries that project and
row security admits it beside the readable projects. A viewer of an app that
reads approved source projects also names the publication: ``granted_project_ids``
then holds the app's own project first and its sources after it, and row
security finds the same sources from the publication.
"""

from __future__ import annotations

from uuid import UUID

from backend.core.auth.base import AuthUser
from backend.core.auth.viewer_principal import is_app_viewer
from backend.core.middleware.principal_context import AccessPrincipal


def _confined_to_one_project(user: AuthUser) -> bool:
    return (
        is_app_viewer(user)
        or user.view_as_user_id is not None
        or user.view_as_role_id is not None
        or bool(user.view_as_group_ids)
    )


def _viewer_project(user: AuthUser) -> UUID | None:
    """The one project a confined caller reads without membership, if its authority names one.

    An app viewer's allowlist is the app's own project first and its approved
    sources after it. For anyone else an allowlist of several projects (a
    key's) names no single project.
    """
    allowlist = user.granted_project_ids
    if not allowlist or not _confined_to_one_project(user):
        return None
    if len(allowlist) == 1 or user.viewer_publication_id is not None:
        return allowlist[0]
    return None


def database_principal(user: AuthUser) -> AccessPrincipal:
    """The identity to stamp on database transactions that run as ``user``."""
    return AccessPrincipal(
        user.principal_kind,
        user.user_id,
        viewer_project_id=_viewer_project(user),
        viewer_publication_id=(
            user.viewer_publication_id if _confined_to_one_project(user) else None
        ),
    )


__all__ = ["database_principal"]
