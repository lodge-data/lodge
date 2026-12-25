"""Per-user theme preferences.

Per-tenant branding (logo, colors, host binding) ships
elsewhere. This module adds the user-side preference that
overrides the tenant default for an individual user across
devices.

Resolution order (frontend uses this; documented here so the
single source of truth is server-side):

  1. ``user.theme_preference`` if set
  2. ``tenant.branding.default_theme`` if set
  3. ``"system"`` (= follow OS preference)

Allowed values: ``"light"``, ``"dark"``, ``"system"``. Pinned
by :data:`ALLOWED_THEMES`. Stored as a VARCHAR column (not a
Postgres enum) so adding ``"high-contrast"`` later is one entry
in this set, not a migration.

Access control:
  - The user-prefs endpoints scope strictly to ``request.user``
    — there is no admin override path here. An admin who wants
    to set a tenant default flips ``BrandingSettings.default_theme``
    via the existing branding endpoint instead.
"""

from __future__ import annotations

import uuid
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator
from sqlmodel import Session

from backend.models.access.users import User
from backend.modules.tenants._user_pref import read_user_pref, write_user_pref

Theme = Literal["light", "dark", "system"]
ALLOWED_THEMES: frozenset[str] = frozenset({"light", "dark", "system"})


class InvalidThemeError(ValueError):
    """Raised when a theme value isn't in :data:`ALLOWED_THEMES`."""


class ThemeAccessDeniedError(PermissionError):
    """Raised when the caller is authenticated but not permitted
    to write theme preferences (e.g. soft-deactivated user). The
    endpoint maps this to 403 — distinct from 404 (LookupError)
    so an inactive user gets the right status code instead of
    "user not found"."""


class ThemePreference(BaseModel):
    """User-side theme preference. ``None`` means "no preference,
    fall back to tenant default"."""

    theme_preference: Optional[str] = Field(
        default=None,
        description=(
            "User-chosen theme. One of 'light', 'dark', 'system', "
            "or null to clear and fall back to the tenant default."
        ),
    )

    @field_validator("theme_preference", mode="before")
    @classmethod
    def _validate_theme(cls, value: Optional[str]) -> Optional[str]:
        # mode="before" so we get the raw input + can lowercase
        # before any further coercion. The accepted set is pinned
        # by ALLOWED_THEMES; OpenAPI consumers infer the value set
        # from the docstring + the validator's error message.
        # Reject non-string non-None inputs eagerly so a future
        # JSON body that sends ``0`` / ``true`` / a list can't
        # bypass the allowlist via Pydantic's lax-mode coercion
        # back to ``"0"`` / ``"True"``.
        if value is None:
            return None
        if not isinstance(value, str):
            raise InvalidThemeError(
                f"theme_preference must be a string; got {type(value).__name__}"
            )
        cleaned = value.strip().lower()
        if cleaned not in ALLOWED_THEMES:
            raise InvalidThemeError(
                f"theme_preference {value!r} must be one of {sorted(ALLOWED_THEMES)} or null"
            )
        return cleaned


def get_user_theme(session: Session, *, user_id: uuid.UUID) -> ThemePreference:
    """Return the user's stored theme preference. Empty
    :class:`ThemePreference` (``theme_preference=None``) when
    unset or when the stored value is no longer in
    :data:`ALLOWED_THEMES` (logged at WARNING)."""
    return read_user_pref(
        session,
        user_id=user_id,
        column="theme_preference",
        allowlist=ALLOWED_THEMES,
        empty=ThemePreference(),
        populated=lambda raw: ThemePreference(theme_preference=raw),  # type: ignore[arg-type]
        label="theme",
    )


def set_user_theme(
    session: Session,
    *,
    user_id: uuid.UUID,
    pref: ThemePreference,
) -> User:
    """Persist a theme preference. Pass ``ThemePreference()``
    (``theme_preference=None``) to CLEAR — the column goes
    NULL and the user falls back to the tenant default on
    every render. Raises :class:`ThemeAccessDeniedError` (403)
    when the user is soft-deactivated; :class:`LookupError`
    (404) when missing."""
    return write_user_pref(
        session,
        user_id=user_id,
        column="theme_preference",
        value=pref.theme_preference,
        access_denied_cls=ThemeAccessDeniedError,
    )


__all__ = [
    "ALLOWED_THEMES",
    "InvalidThemeError",
    "Theme",
    "ThemeAccessDeniedError",
    "ThemePreference",
    "get_user_theme",
    "set_user_theme",
]
