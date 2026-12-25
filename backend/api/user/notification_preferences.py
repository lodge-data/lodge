"""Read and merge the signed-in user's account-wide notification preferences."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, status

from backend.api.auth import get_current_user
from backend.api.deps import get_session, parse_actor
from backend.core.auth.base import AuthUser
from backend.core.ops.audit_log import record_event
from backend.modules.comments.preferences import (
    NotificationPreferenceAccessDeniedError,
    NotificationPreferences,
    get_user_notification_preferences,
    set_user_notification_preferences,
)

logger = logging.getLogger(__name__)


router = APIRouter(
    prefix="/users/me/notification-preferences",
    tags=["users", "notifications"],
)


@router.get("", response_model=NotificationPreferences)
def get_my_preferences(
    user: AuthUser = Depends(get_current_user),
) -> NotificationPreferences:
    user_id = parse_actor(user)
    with get_session() as session:
        try:
            return get_user_notification_preferences(session, user_id=user_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.patch(
    "",
    response_model=NotificationPreferences,
    description="Update supplied notification preferences; omitted settings are preserved.",
)
def patch_my_preferences(
    body: NotificationPreferences,
    user: AuthUser = Depends(get_current_user),
) -> NotificationPreferences:
    user_id = parse_actor(user)
    with get_session() as session:
        try:
            persisted = set_user_notification_preferences(session, user_id=user_id, prefs=body)
        except NotificationPreferenceAccessDeniedError as exc:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        record_event(
            session=session,
            event_type="user.notification_preferences.updated",
            actor=user,
            target_type="user",
            target_id=str(user_id),
            details={"changed_fields": sorted(body.model_fields_set), **persisted.model_dump()},
            required=True,
        )
        session.commit()
        return persisted


__all__ = ["router"]
