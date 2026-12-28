"""``PUT /app-workspaces/{id}/publication/subdomain``: self-serve app subdomain.

Lets the publisher pick a clean ``<slug>.<base>`` address (for example
``basketball.lodge.ac``) for a live publication, or pass ``null`` / ``""`` to
release it. Changes apply immediately without republishing.
"""

from __future__ import annotations

import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field

from backend.api.auth import get_current_user
from backend.api.deps import get_session
from backend.api.public_apps.publication_read import PublicAppPublicationState, publication_read
from backend.api.public_apps.publishing import _require_manage, _workspace_or_404
from backend.core.auth.base import AuthUser
from backend.core.ops.audit_log import record_event
from backend.modules.assets import AssetKind
from backend.modules.public_apps.subdomains import (
    InvalidSubdomainError,
    SubdomainCollisionError,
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


@router.put("/{workspace_id}/publication/subdomain", response_model=PublicAppPublicationState)
def update_publication_subdomain(
    workspace_id: uuid.UUID,
    body: PublicAppSubdomainUpdate,
    request: Request,
    user: AuthUser = Depends(get_current_user),
) -> PublicAppPublicationState:
    """Assign or clear a self-serve ``<slug>.<base>`` address for a live published app."""

    with get_session() as session:
        workspace = _workspace_or_404(session, workspace_id)
        _require_manage(session, workspace, user, request)
        try:
            row = set_publication_subdomain(session, workspace=workspace, slug=body.slug)
        except LookupError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
            ) from exc
        except InvalidSubdomainError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
            ) from exc
        except SubdomainCollisionError as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail=str(exc)
            ) from exc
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
        session.commit()
        return PublicAppPublicationState(
            publication=publication_read(session, row, user, with_token=True),
            can_manage=True,
        )


__all__ = ["PublicAppSubdomainUpdate", "router"]
