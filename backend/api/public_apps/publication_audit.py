"""Audit and default-audience helpers for hosted public app publications."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import Request
from sqlmodel import Session

from backend.api.public_apps.access_settings import PublicAppAccessUpdate, apply_access_update
from backend.core.auth.base import AuthUser
from backend.core.ops.audit_log import record_event
from backend.models.workspaces.app_publications import PublicAppPublication
from backend.modules.assets import AssetKind
from backend.modules.public_apps import audit_prefix, publication_link_token
from backend.modules.public_apps.access import ACCESS_ORGANIZATION, AccessOwner


def record_default_audience(
    session: Session,
    request: Request,
    *,
    user: AuthUser,
    actor_id: uuid.UUID,
    owner: AccessOwner,
    row: PublicAppPublication,
) -> None:
    """Store the organization default as the app's explicit, audited policy.

    Reading no policy as organization-only is new: code from before it, still
    serving during a rolling deploy or back after a rollback, reads no policy
    as anyone with the link. A published app therefore always has a row.
    """

    apply_access_update(
        session,
        request,
        user=user,
        actor_id=actor_id,
        owner=owner,
        body=PublicAppAccessUpdate(mode=ACCESS_ORGANIZATION),
        target_type=AssetKind.APP_WORKSPACE.value,
        target_id=str(row.app_workspace_id),
        audit_details={"publication_id": str(row.id), "chosen_by": "publish_default"},
    )


def audit_publication_event(
    session: Any,
    request: Request,
    *,
    user: AuthUser,
    event_type: str,
    row: PublicAppPublication,
    details: dict[str, Any] | None = None,
) -> None:
    token = publication_link_token(row)
    record_event(
        session=session,
        event_type=event_type,
        actor=user,
        target_type=AssetKind.APP_WORKSPACE.value,
        target_id=str(row.app_workspace_id),
        ip_address=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
        details={
            **({"api_key_id": str(user.api_key_id)} if user.api_key_id else {}),
            "publication_id": str(row.id),
            "project_id": str(row.project_id),
            "revision": row.revision,
            "bundle_sha256": row.bundle_sha256,
            "token_prefix": audit_prefix(token) if token else None,
            **(details or {}),
        },
        required=True,
    )


__all__ = ["audit_publication_event", "record_default_audience"]
