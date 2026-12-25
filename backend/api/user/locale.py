"""Per-user locale preference endpoints.

Two routes — both authenticated, both scoped to ``request.user``
(no admin override path; an admin sets the tenant default via
:class:`BrandingSettings.default_locale`).

  GET   /api/users/me/locale
        Returns the caller's stored locale preference.
        ``{"locale_preference": "en" | "en-US" | ... | null}``.

  PATCH /api/users/me/locale
        Replace the caller's locale preference. Body has the same
        shape as the GET response. ``null`` clears the column,
        making the user fall back to the tenant default.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, status

from backend.api.auth import get_current_user
from backend.api.deps import get_session, parse_actor
from backend.core.auth.base import AuthUser
from backend.modules.tenants.locales import (
    InvalidLocaleError,
    LocaleAccessDeniedError,
    LocalePreference,
    get_user_locale,
    set_user_locale,
)

logger = logging.getLogger(__name__)


router = APIRouter(prefix="/users/me/locale", tags=["users", "locale"])


@router.get("", response_model=LocalePreference)
def get_my_locale(
    user: AuthUser = Depends(get_current_user),
) -> LocalePreference:
    user_id = parse_actor(user)
    with get_session() as session:
        try:
            return get_user_locale(session, user_id=user_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.patch("", response_model=LocalePreference)
def patch_my_locale(
    body: LocalePreference,
    user: AuthUser = Depends(get_current_user),
) -> LocalePreference:
    user_id = parse_actor(user)
    with get_session() as session:
        try:
            set_user_locale(session, user_id=user_id, pref=body)
        except InvalidLocaleError as exc:
            # Defensive: ``LocalePreference``'s validator catches
            # bad values at body-parse time (FastAPI returns 422
            # before this body runs), so this branch is a
            # belt-and-suspenders fallback for direct service-
            # layer callers that bypass the model.
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc
        except LocaleAccessDeniedError as exc:
            # 403: caller is authenticated but not permitted
            # (deactivated mid-session). Distinct from 404 so an
            # inactive user gets the right status, not "not found".
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
        except LookupError as exc:
            # User row missing. Anti-enumeration 404.
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        session.commit()
        # Re-read so the response reflects the actual stored
        # state (matches the theme-preference invariant — a future
        # server-side transform won't silently desync from the body).
        return get_user_locale(session, user_id=user_id)


__all__ = ["router"]
