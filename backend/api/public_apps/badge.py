"""``POST /public-apps/{link}/badge-events``: the app's badge was seen or clicked.

It needs no sign-in, since the sign-in screen shows the badge too, and it
reports only the app and where the badge showed: nothing about the person
looking at it. Each address may report a bounded number of events per hour;
the rest are dropped, never refused, so the page never sees an error.
"""

from __future__ import annotations

import asyncio
import logging

from fastapi import APIRouter, Depends, Request, Response, status
from pydantic import BaseModel

from backend.api.client_address import client_address
from backend.api.public_apps.scope import NO_STORE_HEADERS, PublicAppRequest, public_app_entry
from backend.core.clients.fixed_window import count_in_window
from backend.modules.analytics.referral_events import BADGE_EMITTERS, BadgeAction, BadgeSurface

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/public-apps", tags=["public-apps"])

#: Badge events one address may report per hour across every app.
BADGE_EVENTS_PER_HOUR = 120


class PublicAppBadgeEvent(BaseModel):
    model_config = {"extra": "forbid"}

    action: BadgeAction
    surface: BadgeSurface


def _within_hourly_budget(request: Request) -> bool:
    address = client_address(request)
    try:
        (count,) = count_in_window(
            "app-badge-events", [f"ip:{address}"], window_seconds=3600
        ).counts
    except Exception:
        logger.warning("badge event rate limit unavailable; event dropped", exc_info=True)
        return False
    return count <= BADGE_EVENTS_PER_HOUR


@router.post(
    "/{token}/badge-events",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    operation_id="public_app_badge_event",
)
async def record_badge_event(
    body: PublicAppBadgeEvent,
    request: Request,
    app: PublicAppRequest = Depends(public_app_entry),
) -> Response:
    """Report that the app's badge was seen or clicked. Always 204 for a usable link."""

    scope = app.scope
    if scope.app_workspace_id is not None and await asyncio.to_thread(
        _within_hourly_budget, request
    ):
        BADGE_EMITTERS[body.action](
            tenant_id=scope.tenant_id,
            app_workspace_id=scope.app_workspace_id,
            surface=body.surface,
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT, headers=NO_STORE_HEADERS)


__all__ = ["BADGE_EVENTS_PER_HOUR", "router"]
