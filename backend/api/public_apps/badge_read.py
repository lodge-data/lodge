"""A hosted app's "Built with Lodge" badge, as the public page sees it.

The manifest and the sign-in answer both carry :class:`PublicAppBadgeRead`
(``null`` when the app's managers hid the badge), so the page can link the
badge to Lodge signup with the app's referral code.
"""

from __future__ import annotations

import uuid

from pydantic import BaseModel, Field
from sqlmodel import Session

from backend.modules.public_apps import PublicAppScope
from backend.modules.public_apps.badge import badge_view


class PublicAppBadgeRead(BaseModel):
    """What the badge link carries. ``null`` in its place means the badge is hidden."""

    referral_code: str | None = Field(
        description=(
            "The app's opaque referral code, or null when the app has none yet. It names "
            "the app only to Lodge and grants nothing."
        )
    )
    app_id: uuid.UUID = Field(description="The app's id, the badge link's default campaign.")
    utm_source: str | None = Field(
        default=None,
        description="The link's utm_source, or null for the default, 'built_with_lodge'.",
    )
    utm_campaign: str | None = Field(
        default=None,
        description="The link's utm_campaign, or null for the default, the app's id.",
    )


def badge_read(session: Session, scope: PublicAppScope) -> PublicAppBadgeRead | None:
    """The badge of the hosted app ``scope`` opens; ``None`` when hidden or not hosted."""

    if scope.app_workspace_id is None:
        return None
    view = badge_view(session, scope.app_workspace_id)
    if not view.shown:
        return None
    return PublicAppBadgeRead(
        referral_code=view.referral_code,
        app_id=scope.app_workspace_id,
        utm_source=view.utm_source,
        utm_campaign=view.utm_campaign,
    )


__all__ = ["PublicAppBadgeRead", "badge_read"]
