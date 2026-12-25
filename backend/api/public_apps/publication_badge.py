"""``PUT /app-workspaces/{id}/publication/badge``: the app's Lodge badge.

A published app shows a small "Built with Lodge" badge and, on its sign-in
screen, one "build your own" line. Both are on by default. The people who may
publish the app may hide them, and may name the campaign their signup link
carries (``utm_source``, ``utm_campaign``) so signups from one app or program
can be counted apart. Changes apply without republishing.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from backend.api.auth import get_current_user
from backend.api.deps import get_session
from backend.api.public_apps.publication_read import PublicAppPublicationState, publication_read
from backend.api.public_apps.publishing import _require_manage, _workspace_or_404
from backend.core.auth.base import AuthUser
from backend.core.ops.audit_log import record_event
from backend.models.workspaces.public_app_badges import CAMPAIGN_TAG_PATTERN
from backend.modules.assets import AssetKind
from backend.modules.public_apps import live_publication
from backend.modules.public_apps.badge import CAMPAIGN_TAGS, set_badge

router = APIRouter(prefix="/app-workspaces", tags=["app-workspaces"])


def _campaign_tag(default_note: str):
    return Field(
        default=None,
        pattern=CAMPAIGN_TAG_PATTERN,
        description=(
            f"A lowercase slug the badge's signup link carries. Null restores the default, "
            f"{default_note}. Left out, it keeps its current value."
        ),
    )


class PublicAppBadgeUpdate(BaseModel):
    model_config = {"extra": "forbid"}

    shown: bool
    utm_source: str | None = _campaign_tag("'built_with_lodge'")
    utm_campaign: str | None = _campaign_tag("the app's id")


@router.put("/{workspace_id}/publication/badge", response_model=PublicAppPublicationState)
def update_publication_badge(
    workspace_id: uuid.UUID,
    body: PublicAppBadgeUpdate,
    request: Request,
    user: AuthUser = Depends(get_current_user),
) -> PublicAppPublicationState:
    """Show or hide the app's "Built with Lodge" badge and set the campaign its link carries."""

    with get_session() as session:
        workspace = _workspace_or_404(session, workspace_id)
        _require_manage(session, workspace, user, request)
        changes = body.model_dump(include=set(CAMPAIGN_TAGS), exclude_unset=True)
        badge = set_badge(session, workspace, shown=body.shown, campaign=changes)
        record_event(
            session=session,
            event_type="public_app.badge.update",
            actor=user,
            target_type=AssetKind.APP_WORKSPACE.value,
            target_id=str(workspace.id),
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
            details={
                "project_id": str(workspace.project_id),
                "shown": badge.shown,
                "utm_source": badge.utm_source,
                "utm_campaign": badge.utm_campaign,
                "changed": sorted(changes),
            },
            required=True,
        )
        session.commit()
        row = live_publication(session, workspace.id)
        return PublicAppPublicationState(
            publication=publication_read(session, row, user, with_token=True)
            if row is not None
            else None,
            can_manage=True,
        )


__all__ = ["PublicAppBadgeUpdate", "router"]
