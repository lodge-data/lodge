"""Typed emitters for the shared-app growth loop.

A published app's "Built with Lodge" badge is seen (``app_badge_viewed``) and
clicked (``app_badge_clicked``), and a signup that arrives with the badge's
attribution is ``referral_signup_requested``. The badge events belong to the
publishing tenant and to no person: a guest of a customer's app is never
profiled. The signup event belongs to the landing visitor, like the rest of
the signup funnel. These live beside ``events.py`` and reuse its helpers.
"""

from __future__ import annotations

import uuid
from typing import Literal

from sqlalchemy.orm import Session

from backend.modules.analytics.events import _capture, _known_code, _visitor_event

BadgeAction = Literal["viewed", "clicked"]
BadgeSurface = Literal["chrome", "sign_in"]


def app_badge_viewed(
    *, tenant_id: uuid.UUID | None, app_workspace_id: uuid.UUID, surface: BadgeSurface
) -> None:
    _capture(
        None,
        "app_badge_viewed",
        tenant_id=tenant_id,
        app_workspace_id=app_workspace_id,
        surface=surface,
    )


def app_badge_clicked(
    *, tenant_id: uuid.UUID | None, app_workspace_id: uuid.UUID, surface: BadgeSurface
) -> None:
    _capture(
        None,
        "app_badge_clicked",
        tenant_id=tenant_id,
        app_workspace_id=app_workspace_id,
        surface=surface,
    )


#: The emitter for each badge action, one typed emitter per event.
BADGE_EMITTERS = {"viewed": app_badge_viewed, "clicked": app_badge_clicked}


def referral_signup_requested(
    *,
    signup_id: uuid.UUID,
    anonymous_id: str | None,
    referral_status: str,
    referral_tenant_id: uuid.UUID | None,
    referral_app_workspace_id: uuid.UUID | None,
    utm_source: str | None,
    utm_medium: str | None,
    utm_campaign: str | None,
    session: Session | None = None,
) -> None:
    """Campaign tags arrive from any link on the internet. One that is not a
    short code is left out of the event rather than dropping the event."""

    _visitor_event(
        session,
        "referral_signup_requested",
        signup_id=signup_id,
        anonymous_id=anonymous_id,
        referral_status=referral_status,
        referral_tenant_id=referral_tenant_id,
        referral_app_workspace_id=referral_app_workspace_id,
        utm_source=_known_code(utm_source),
        utm_medium=_known_code(utm_medium),
        utm_campaign=_known_code(utm_campaign),
    )


__all__ = [
    "BADGE_EMITTERS",
    "BadgeAction",
    "BadgeSurface",
    "app_badge_clicked",
    "app_badge_viewed",
    "referral_signup_requested",
]
