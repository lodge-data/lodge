"""``PUT /app-workspaces/{id}/publication/subdomain``: self-serve app subdomain.

Lets the publisher pick a clean ``<slug>.<base>`` address (for example
``basketball.lodge.ac``) for a live publication, or pass ``null`` / ``""`` to
release it. Changes apply immediately without republishing.
"""

from __future__ import annotations

import uuid
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field

from backend.api.auth import get_current_user
from backend.api.deps import get_session
from backend.api.public_apps.publication_read import PublicAppPublicationState, publication_state
from backend.core.auth.base import AuthUser
from backend.core.ops.audit_log import record_event
from backend.models.workspaces.app import AppWorkspace
from backend.models.workspaces.app_publications import PublicAppPublication
from backend.modules.assets import AssetKind
from backend.modules.public_apps.subdomains import (
    InvalidSubdomainError,
    SubdomainCollisionError,
    check_subdomain_available,
    set_publication_subdomain,
    subdomain_hostname,
)

router = APIRouter(prefix="/app-workspaces", tags=["app-workspaces"])


class PublicAppSubdomainUpdate(BaseModel):
    model_config = {"extra": "forbid"}

    slug: Optional[str] = Field(
        default=None,
        max_length=63,
        description="Subdomain label under the deployment's app subdomain base, or null to clear.",
    )


def precheck_publish_subdomain(
    session: Any,
    *,
    workspace: AppWorkspace,
    slug: str,
) -> None:
    """Reject malformed or colliding subdomain slugs before creating a publication."""
    from backend.modules.public_apps.service import live_publication

    existing = live_publication(session, workspace.id)
    try:
        check_subdomain_available(
            session,
            workspace=workspace,
            slug=slug,
            exclude_publication_id=existing.id if existing is not None else None,
        )
    except InvalidSubdomainError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    except SubdomainCollisionError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


def apply_publication_subdomain(
    session: Any,
    request: Request,
    *,
    user: AuthUser,
    workspace: AppWorkspace,
    slug: Optional[str],
) -> PublicAppPublication:
    """Validate, persist, and audit a self-serve subdomain update in the caller's transaction."""
    try:
        row = set_publication_subdomain(session, workspace=workspace, slug=slug)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except InvalidSubdomainError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    except SubdomainCollisionError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    record_event(
        session=session,
        event_type="public_app.subdomain.update",
        actor=user,
        target_type=AssetKind.APP_WORKSPACE.value,
        target_id=str(workspace.id),
        ip_address=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
        details={
            "project_id": str(workspace.project_id),
            "publication_id": str(row.id),
            "subdomain_slug": row.subdomain_slug,
            "hostname": subdomain_hostname(row.subdomain_slug),
        },
        required=True,
    )
    return row


@router.put("/{workspace_id}/publication/subdomain", response_model=PublicAppPublicationState)
def update_publication_subdomain(
    workspace_id: uuid.UUID,
    body: PublicAppSubdomainUpdate,
    request: Request,
    user: AuthUser = Depends(get_current_user),
) -> PublicAppPublicationState:
    """Assign or clear a self-serve ``<slug>.<base>`` address for a live published app."""

    from backend.api.public_apps.publishing import _require_manage, _workspace_or_404

    with get_session() as session:
        workspace = _workspace_or_404(session, workspace_id)
        _require_manage(session, workspace, user, request)
        row = apply_publication_subdomain(
            session, request, user=user, workspace=workspace, slug=body.slug
        )
        session.commit()
        return publication_state(
            session,
            tenant_id=workspace.tenant_id,
            row=row,
            user=user,
            can_manage=True,
        )


__all__ = [
    "PublicAppSubdomainUpdate",
    "apply_publication_subdomain",
    "precheck_publish_subdomain",
    "router",
]
