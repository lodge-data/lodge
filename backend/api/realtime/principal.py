"""Restore a signed collaboration token's current reader before accessing content."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from fastapi import HTTPException
from sqlmodel import Session

from backend.api.realtime.access import _verify_asset_access
from backend.core.auth.base import AuthUser
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind


@contextmanager
def realtime_principal_scope(session: Session, payload: dict[str, Any]) -> Iterator[None]:
    """Accept only claims already verified by the collaboration token decoder."""
    try:
        actor_id = uuid.UUID(payload["sub"])
        project_id = uuid.UUID(payload["project_id"])
        asset_id = uuid.UUID(payload["asset_id"])
        asset_kind = AssetKind(payload["asset_kind"])
        if payload["mode"] not in {"read", "write"}:
            raise ValueError("invalid collaboration mode")
    except (KeyError, ValueError, TypeError) as exc:
        raise HTTPException(status_code=401, detail="Invalid token") from exc
    user = session.get(User, actor_id)
    project = session.get(Project, project_id)
    if user is None or not user.is_active or project is None:
        raise HTTPException(status_code=401, detail="Invalid token")
    caller = AuthUser(
        user_id=str(user.id),
        email=user.email,
        display_name=user.display_name,
        is_admin=user.is_admin,
        tenant_id=user.tenant_id,
    )
    with (
        principal_scope(AccessPrincipal("user", caller.user_id)),
        tenant_scope(project.tenant_id),
    ):
        try:
            actual_project, _ = _verify_asset_access(
                session,
                asset_kind=asset_kind,
                asset_id=asset_id,
                user=caller,
                required_capability=(
                    "asset.write.content" if payload["mode"] == "write" else "asset.read.metadata"
                ),
            )
        except HTTPException as exc:
            if exc.status_code == 404:
                raise HTTPException(
                    status_code=403, detail="Collaboration document unavailable"
                ) from exc
            raise
        if actual_project != project_id:
            raise HTTPException(status_code=403, detail="Token scope mismatch")
        yield
