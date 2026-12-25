"""Per-user notification preferences.

Account-wide delivery controls apply to every project and channel.
Muted activity categories and individual events are stored in the user's
notification preference document. Partial updates preserve omitted settings.

Read path is fail-loud on missing/inactive users — the endpoint
maps to 404 (anti-enumeration). Write path is ALSO fail-loud on
inactive users so a deactivated session can't keep flipping their
own preferences (matches the locale-preference precedent in
:mod:`backend.modules.tenants.locales`).
"""

from __future__ import annotations

import logging
import uuid

from pydantic import BaseModel, Field, field_validator
from sqlmodel import Session

from backend.models.access.users import User
from backend.modules.events.registry import DOMAIN_EVENT_REGISTRY, DOMAIN_EVENT_SPECS

logger = logging.getLogger(__name__)


class NotificationPreferences(BaseModel):
    """Public DTO for the user's notification preferences.

    Explicit defaults support accounts without saved notification settings.
    """

    model_config = {"from_attributes": True}

    mention_notifications_enabled: bool = True
    muted_categories: list[str] = Field(default_factory=list)
    muted_events: list[str] = Field(default_factory=list)

    @field_validator("muted_categories")
    @classmethod
    def known_categories(cls, values: list[str]) -> list[str]:
        unknown = set(values) - {spec.category for spec in DOMAIN_EVENT_SPECS}
        if unknown:
            raise ValueError("Unknown notification categories: " + ", ".join(sorted(unknown)))
        return sorted(set(values))

    @field_validator("muted_events")
    @classmethod
    def known_events(cls, values: list[str]) -> list[str]:
        unknown = set(values) - DOMAIN_EVENT_REGISTRY.keys()
        if unknown:
            raise ValueError("Unknown notification events: " + ", ".join(sorted(unknown)))
        return sorted(set(values))


class NotificationPreferenceAccessDeniedError(PermissionError):
    """Raised when an inactive user tries to mutate preferences.
    Endpoint maps to 403."""


def get_user_notification_preferences(
    session: Session,
    *,
    user_id: uuid.UUID,
) -> NotificationPreferences:
    """Return the user's notification preferences. Raises
    :class:`LookupError` on missing user — endpoint maps to 404."""
    user = session.get(User, user_id)
    if user is None:
        raise LookupError(f"user {user_id} not found")
    return NotificationPreferences(
        mention_notifications_enabled=user.mention_notifications_enabled,
        muted_categories=(user.notification_preferences or {}).get("muted_categories", []),
        muted_events=(user.notification_preferences or {}).get("muted_events", []),
    )


def set_user_notification_preferences(
    session: Session,
    *,
    user_id: uuid.UUID,
    prefs: NotificationPreferences,
) -> NotificationPreferences:
    """Merge explicitly supplied preferences without resetting other settings.

    Caller owns the transaction. Returns the persisted state via a
    flushed read so a future server-side transform (e.g. coercing
    a deprecated value) is reflected in the response without the
    endpoint having to re-query.
    """
    user = session.get(User, user_id)
    if user is None:
        raise LookupError(f"user {user_id} not found")
    if not user.is_active:
        raise NotificationPreferenceAccessDeniedError(
            f"user {user_id} is inactive; cannot mutate preferences"
        )
    if "mention_notifications_enabled" in prefs.model_fields_set:
        user.mention_notifications_enabled = prefs.mention_notifications_enabled
    settings = dict(user.notification_preferences or {})
    for key in ("muted_categories", "muted_events"):
        if key in prefs.model_fields_set:
            settings[key] = sorted(set(getattr(prefs, key)))
    user.notification_preferences = settings
    session.add(user)
    session.flush()
    # Construct explicitly from the now-flushed column values so the
    # response shape stays decoupled from any other User column. An
    # ``model_validate(user)`` form would pull every declared field
    # off the ORM row and risk lazy-loading on an expired object.
    return NotificationPreferences(
        mention_notifications_enabled=user.mention_notifications_enabled,
        muted_categories=(user.notification_preferences or {}).get("muted_categories", []),
        muted_events=(user.notification_preferences or {}).get("muted_events", []),
    )


__all__ = [
    "NotificationPreferenceAccessDeniedError",
    "NotificationPreferences",
    "get_user_notification_preferences",
    "set_user_notification_preferences",
]
