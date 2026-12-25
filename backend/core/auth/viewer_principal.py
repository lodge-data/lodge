"""The principals that read through a published app.

A published app runs as whoever is viewing it, through the same handlers, the
same authorization resolver and the same row-level security as any other
reader:

* a **guest** (``guest``) is a signed-in person of the app's tenant, created on
  first sign-in or invited by an administrator. It reads as itself: its own
  grants decide what it sees, and nothing is shared between guests;
* the **anonymous reader** (``public_app``) is a visitor who opened an
  anyone-with-the-link app without signing in. It holds no grants, so it reads
  only records that carry no access requirement.

Both are confined to the project the app was published from and the source
projects its owners approved for it (``publication_source_projects``), in the
publication's tenant, hold the built-in viewer capabilities there and no role,
and are never write actors (``parse_user_actor_id`` refuses them). They are
built only by the public-app routes after a verified link or credential; nothing
a client sends can produce one.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Any, Literal

from backend.core.auth.base import AuthUser

PUBLIC_APP_PRINCIPAL_KIND: Literal["public_app"] = "public_app"
GUEST_PRINCIPAL_KIND: Literal["guest"] = "guest"
APP_VIEWER_KINDS = frozenset({PUBLIC_APP_PRINCIPAL_KIND, GUEST_PRINCIPAL_KIND})
#: Every route a published-app viewer reaches lives under this path.
PUBLIC_APP_PATH_PREFIX = "/api/public-apps/"


def anonymous_reader_principal(
    *,
    publication_id: uuid.UUID,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    display_name: str,
    source_project_ids: Sequence[uuid.UUID] = (),
) -> AuthUser:
    """The reader of an anyone-with-the-link app who did not sign in."""

    return AuthUser(
        # Not a UUID on purpose: anything that parses a user id from it fails
        # closed instead of matching a real ``users.id``.
        user_id=f"public-app:{publication_id}",
        email=f"public-app+{publication_id}@public.lodge.invalid",
        display_name=f"Public app: {display_name}"[:200],
        is_admin=False,
        principal_kind=PUBLIC_APP_PRINCIPAL_KIND,
        tenant_id=tenant_id,
        granted_scopes=["read:entities"],
        granted_project_ids=[project_id, *source_project_ids],
        viewer_publication_id=publication_id,
    )


def guest_principal(
    *,
    guest_id: uuid.UUID,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    display_name: str,
    publication_id: uuid.UUID | None = None,
    source_project_ids: Sequence[uuid.UUID] = (),
) -> AuthUser:
    """A signed-in guest reading an app's project and its approved sources."""

    return AuthUser(
        user_id=str(guest_id),
        email=f"guest+{guest_id}@guest.lodge.invalid",
        display_name=display_name[:200] or "Guest",
        is_admin=False,
        principal_kind=GUEST_PRINCIPAL_KIND,
        tenant_id=tenant_id,
        granted_scopes=["read:entities"],
        granted_project_ids=[project_id, *source_project_ids],
        viewer_publication_id=publication_id,
    )


def is_app_viewer(user: Any) -> bool:
    """A guest or an anonymous reader: someone reading through a published app."""
    return (
        getattr(user, "principal_kind", None) in APP_VIEWER_KINDS
        or getattr(user, "public_app_viewer", False) is True
    )


def reads_through_app(user: Any) -> bool:
    """Whether ``user`` reads through a published app: an app viewer, or any
    principal confined to one publication (``viewer_publication_id``). Such a
    reader holds the built-in viewer capabilities, content read among them, so
    its document content comes only from the documents the app releases."""
    return getattr(user, "viewer_publication_id", None) is not None or is_app_viewer(user)


def is_anonymous_reader(user: Any) -> bool:
    return getattr(user, "principal_kind", None) == PUBLIC_APP_PRINCIPAL_KIND


__all__ = [
    "APP_VIEWER_KINDS",
    "GUEST_PRINCIPAL_KIND",
    "PUBLIC_APP_PATH_PREFIX",
    "PUBLIC_APP_PRINCIPAL_KIND",
    "anonymous_reader_principal",
    "guest_principal",
    "is_anonymous_reader",
    "is_app_viewer",
    "user_viewer_principal",
    "reads_through_app",
]


def user_viewer_principal(
    *,
    user_id: uuid.UUID,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    display_name: str,
    publication_id: uuid.UUID | None = None,
    source_project_ids: Sequence[uuid.UUID] = (),
) -> AuthUser:
    """A verified existing user, confined to one app's projects and read actions."""
    return AuthUser(
        user_id=str(user_id),
        email=f"viewer+{user_id}@public.lodge.invalid",
        display_name=display_name,
        principal_kind="user",
        tenant_id=tenant_id,
        public_app_viewer=True,
        granted_scopes=["read:entities"],
        granted_project_ids=[project_id, *source_project_ids],
        viewer_publication_id=publication_id,
    )
