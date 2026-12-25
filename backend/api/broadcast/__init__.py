"""Endpoints returning the broadcast messages currently active for a caller.

Two endpoints:

- `GET /broadcast/active` — public, no auth, returns only messages with
  `target_audience="all"`. Used by the login page and anonymous clients.
- `GET /broadcast/active/authenticated` — requires auth, returns
  messages targeted at authenticated users (audience "all" and
  "authenticated", plus "admins" if the caller is an admin), limited to
  deployment-wide broadcasts and the caller's own tenant's.

Both endpoints apply the same time-window filter (starts_at / ends_at)
and sort by severity (critical > warning > info) so the banner renders
the most severe first.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import sqlalchemy as sa
from fastapi import APIRouter, Depends, Query
from sqlalchemy import select as sa_select

from backend.api.auth import get_current_user
from backend.api.deps import get_session, verify_project_capability
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.models.communications.broadcast_messages import (
    ActiveBroadcastMessage,
    BroadcastMessage,
)

router = APIRouter(prefix="/broadcast", tags=["broadcast"])


_SEVERITY_ORDER = {"critical": 0, "warning": 1, "info": 2}


def _filter_and_sort(
    messages: list[BroadcastMessage], now: datetime
) -> list[ActiveBroadcastMessage]:
    """Apply the time-window filter and the severity sort.

    Done in Python rather than SQL because it's trivial at the small-
    deployment scale (expected row count is single digits) and keeps
    the SQL portable.
    """
    active = [
        m
        for m in messages
        if (m.starts_at is None or m.starts_at <= now) and (m.ends_at is None or m.ends_at > now)
    ]
    active.sort(key=lambda m: _SEVERITY_ORDER.get(m.severity, 99))
    return [
        ActiveBroadcastMessage(
            id=m.id,
            message=m.message,
            severity=m.severity,
            dismissible=m.dismissible,
        )
        for m in active
    ]


@router.get("/active", response_model=list[ActiveBroadcastMessage])
def list_active_broadcasts_public() -> list[ActiveBroadcastMessage]:
    """Return currently-active broadcast messages for anonymous clients.

    Only returns deployment-wide (no tenant) messages with
    `target_audience="all"`. Safe to call
    without authentication; used by the login page.
    """
    now = datetime.now(timezone.utc)
    with get_session() as session:
        stmt = (
            sa_select(BroadcastMessage)
            .where(BroadcastMessage.target_audience == "all")
            .where(BroadcastMessage.project_id.is_(None))
            # Anonymous clients have no tenant: only deployment-wide
            # broadcasts may reach the login page.
            .where(BroadcastMessage.tenant_id.is_(None))
        )
        rows = session.execute(stmt).scalars().all()
    return _filter_and_sort(list(rows), now)


@router.get(
    "/active/authenticated",
    response_model=list[ActiveBroadcastMessage],
)
def list_active_broadcasts_authenticated(
    user: AuthUser = Depends(get_current_user),
    project_id: uuid.UUID | None = Query(default=None),
) -> list[ActiveBroadcastMessage]:
    """Return currently-active broadcast messages for authenticated callers.

    Includes messages targeted at `all` and `authenticated`, plus
    `admins` messages when the caller is an admin. If ``project_id``
    is supplied, the caller must have project access and receives both
    global and project-scoped broadcasts.
    """
    audiences = {"all", "authenticated"}
    if user.is_admin:
        audiences.add("admins")

    now = datetime.now(timezone.utc)
    with get_session() as session:
        # Deployment-wide (NULL-tenant) broadcasts plus the caller's own tenant's.
        caller_tenant = get_tenant_id()
        tenant_scope = [BroadcastMessage.tenant_id.is_(None)]
        if caller_tenant is not None:
            tenant_scope.append(BroadcastMessage.tenant_id == caller_tenant)
        project_scope = [BroadcastMessage.project_id.is_(None)]
        if project_id is not None:
            verify_project_capability(session, project_id, user, "project.read")
            project_scope.append(BroadcastMessage.project_id == project_id)
            # Access to the project already proves the caller may see its
            # broadcasts, whichever tenant the project sits in.
            tenant_scope.append(BroadcastMessage.project_id == project_id)
        stmt = (
            sa_select(BroadcastMessage)
            .where(
                BroadcastMessage.target_audience.in_(audiences)  # type: ignore[attr-defined]
            )
            .where(sa.or_(*project_scope))
            .where(sa.or_(*tenant_scope))
        )
        rows = session.execute(stmt).scalars().all()
    return _filter_and_sort(list(rows), now)
