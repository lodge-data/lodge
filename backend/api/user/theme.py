"""Per-user theme preference endpoints.

Two routes — both authenticated, both scoped to ``request.user``
(no admin override path here; an admin sets the tenant default
via :class:`BrandingSettings.default_theme` instead).

  GET   /api/users/me/theme
        Returns the caller's stored theme preference.
        ``{"theme_preference": "light" | "dark" | "system" | null}``.

  PATCH /api/users/me/theme
        Replace the caller's theme preference. Body has the same
        shape as the GET response. ``null`` clears the column,
        making the user fall back to the tenant default.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, status

from backend.api.auth import get_current_user
from backend.api.deps import get_session, parse_actor
from backend.core.auth.base import AuthUser
from backend.modules.tenants.themes import (
    InvalidThemeError,
    ThemeAccessDeniedError,
    ThemePreference,
    get_user_theme,
    set_user_theme,
)

logger = logging.getLogger(__name__)


router = APIRouter(prefix="/users/me/theme", tags=["users", "theme"])


@router.get("", response_model=ThemePreference)
def get_my_theme(
    user: AuthUser = Depends(get_current_user),
) -> ThemePreference:
    user_id = parse_actor(user)
    with get_session() as session:
        try:
            return get_user_theme(session, user_id=user_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.patch("", response_model=ThemePreference)
def patch_my_theme(
    body: ThemePreference,
    user: AuthUser = Depends(get_current_user),
) -> ThemePreference:
    user_id = parse_actor(user)
    with get_session() as session:
        try:
            set_user_theme(session, user_id=user_id, pref=body)
        except InvalidThemeError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc
        except ThemeAccessDeniedError as exc:
            # 403: caller is authenticated but not permitted
            # (deactivated mid-session). Distinct from 404 so an
            # inactive user gets the right status, not "not found".
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
        except LookupError as exc:
            # User row missing. Anti-enumeration 404.
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        session.commit()
        # Re-read so the response reflects what's actually in
        # the DB (not just what was validated). Costs one extra
        # round-trip per write but write-rate is low and the
        # invariant "response == stored state" matters for the
        # JSONB-drift recovery path: if a concurrent write or a
        # future server-side transform diverges from the request
        # body, the response stays accurate.
        return get_user_theme(session, user_id=user_id)


__all__ = ["router"]
