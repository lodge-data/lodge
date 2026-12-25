"""Self-serve CRUD for the caller's own notification subscriptions.

All routes operate on the logged-in user's rows only. Subscription
ownership is enforced in SQL via the ``user_id`` filter: a user who
tries to fetch / modify / delete another user's subscription by guessing
its uuid gets the same 404 as if the row didn't exist, so no
differential response leaks whether the id belongs to somebody else.

The admin "manage subscriptions on behalf of X" surface lives at
``backend/api/admin.py`` under ``/admin/users/{user_id}/subscriptions``.
Two routers because the permission shape differs (caller == subject vs.
caller == admin); the service layer in
``backend/modules/notifications/subscriptions.py`` is shared.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_project_access,
    verify_project_export_controls,
)
from backend.core.auth.base import AuthUser
from backend.models.communications.notification_subscriptions import (
    DELIVERY_CHANNELS,
    NotificationSubscription,
)
from backend.modules.events.registry import DOMAIN_EVENT_SPECS
from backend.modules.notifications.subscriptions import (
    DuplicateSubscriptionError,
    UnknownDeliveryError,
    create_subscription,
    delete_subscription,
    get_subscription,
    list_user_subscriptions,
    pause_subscription,
    resume_subscription,
    update_subscription,
)

router = APIRouter(prefix="/notifications/subscriptions", tags=["notifications"])


class SubscriptionRead(BaseModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    user_id: uuid.UUID
    project_id: uuid.UUID
    asset_kind: Optional[str]
    asset_id: Optional[uuid.UUID]
    delivery: str
    verb_patterns: dict[str, Any]
    paused_at: Optional[datetime]
    created_at: datetime
    updated_at: datetime


class SubscriptionCreate(BaseModel):
    project_id: uuid.UUID
    delivery: str
    asset_kind: Optional[str] = None
    asset_id: Optional[uuid.UUID] = None
    verb_patterns: Optional[dict[str, Any]] = None


class SubscriptionUpdate(BaseModel):
    delivery: Optional[str] = None
    verb_patterns: Optional[dict[str, Any]] = None


def _sub_or_404(
    session, subscription_id: uuid.UUID, user_id: uuid.UUID
) -> NotificationSubscription:
    """Fetch a subscription ONLY if it belongs to ``user_id``. Returns
    404 otherwise — same response as "doesn't exist" so existence of
    other users' rows doesn't leak through a 403 vs 404 distinction."""
    row = get_subscription(session, subscription_id)
    if row is None or row.user_id != user_id:
        raise HTTPException(status_code=404, detail="Subscription not found")
    return row


def _domain_error(exc: Exception) -> HTTPException:
    if isinstance(exc, UnknownDeliveryError):
        return HTTPException(
            status_code=400,
            detail=f"Delivery must be one of {list(DELIVERY_CHANNELS)}",
        )
    if isinstance(exc, DuplicateSubscriptionError):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    if isinstance(exc, ValueError):
        return HTTPException(status_code=400, detail=str(exc))
    return HTTPException(status_code=500, detail="Internal error")


class NotificationEventType(BaseModel):
    value: str
    label: str
    description: str
    category: str


@router.get("/event-types", response_model=list[NotificationEventType])
async def list_event_types(
    _user: AuthUser = Depends(get_current_user),
) -> list[NotificationEventType]:
    """Static activity catalog; contains no user, project, or tenant data."""
    return [
        NotificationEventType(
            value=spec.verb,
            label=spec.label,
            description=spec.description,
            category=spec.category,
        )
        for spec in DOMAIN_EVENT_SPECS
        if not spec.deprecated
    ]


@router.get("", response_model=list[SubscriptionRead])
def list_mine(
    user: AuthUser = Depends(get_current_user),
) -> list[SubscriptionRead]:
    caller = parse_actor(user)
    with get_session() as session:
        rows = list_user_subscriptions(session, caller)
        return [SubscriptionRead.model_validate(r) for r in rows]


@router.post("", response_model=SubscriptionRead, status_code=201)
def create_mine(
    body: SubscriptionCreate,
    user: AuthUser = Depends(get_current_user),
) -> SubscriptionRead:
    caller = parse_actor(user)
    with get_session() as session:
        # Enforce project access at create time so a user can't
        # subscribe to a project they can't see — a successful
        # create would otherwise leak project existence via the
        # subsequent event stream.
        verify_project_access(session, body.project_id, user, capability="asset.read.metadata")
        verify_project_export_controls(
            session,
            body.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        try:
            row = create_subscription(
                session,
                user_id=caller,
                project_id=body.project_id,
                delivery=body.delivery,
                asset_kind=body.asset_kind,
                asset_id=body.asset_id,
                verb_patterns=body.verb_patterns,
            )
            session.commit()
            session.refresh(row)
        except (UnknownDeliveryError, DuplicateSubscriptionError, ValueError) as exc:
            raise _domain_error(exc) from exc
    return SubscriptionRead.model_validate(row)


@router.patch("/{subscription_id}", response_model=SubscriptionRead)
def patch_mine(
    subscription_id: uuid.UUID,
    body: SubscriptionUpdate,
    user: AuthUser = Depends(get_current_user),
) -> SubscriptionRead:
    caller = parse_actor(user)
    with get_session() as session:
        _sub_or_404(session, subscription_id, caller)
        try:
            row = update_subscription(
                session,
                subscription_id,
                delivery=body.delivery,
                verb_patterns=body.verb_patterns,
            )
            session.commit()
            session.refresh(row)
        except (UnknownDeliveryError, DuplicateSubscriptionError, ValueError) as exc:
            raise _domain_error(exc) from exc
    return SubscriptionRead.model_validate(row)


@router.post("/{subscription_id}/pause", response_model=SubscriptionRead)
def pause_mine(
    subscription_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> SubscriptionRead:
    caller = parse_actor(user)
    with get_session() as session:
        _sub_or_404(session, subscription_id, caller)
        row = pause_subscription(session, subscription_id)
        session.commit()
        session.refresh(row)
    return SubscriptionRead.model_validate(row)


@router.post("/{subscription_id}/resume", response_model=SubscriptionRead)
def resume_mine(
    subscription_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> SubscriptionRead:
    caller = parse_actor(user)
    with get_session() as session:
        _sub_or_404(session, subscription_id, caller)
        row = resume_subscription(session, subscription_id)
        session.commit()
        session.refresh(row)
    return SubscriptionRead.model_validate(row)


@router.delete("/{subscription_id}", status_code=204)
def delete_mine(
    subscription_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> None:
    caller = parse_actor(user)
    with get_session() as session:
        _sub_or_404(session, subscription_id, caller)
        delete_subscription(session, subscription_id)
        session.commit()
