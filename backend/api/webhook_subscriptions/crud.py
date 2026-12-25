"""Webhook subscription CRUD and secret rotation routes."""

from __future__ import annotations

import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlmodel import Session

from backend.api.auth.tenant_capabilities import (
    require_administrator,
    require_tenant_capability,
)
from backend.api.deps import (
    assert_project_tenant_visible,
    get_session,
    parse_actor,
    verify_project_capability,
)
from backend.api.webhook_subscriptions.event_types import (
    WEBHOOK_EVENT_TYPES,
    WEBHOOK_PATTERN_SUGGESTIONS,
    WebhookEventTypesResponse,
)
from backend.api.webhook_subscriptions.serialization import _to_read
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.models.communications.webhook_subscriptions import (
    WebhookSubscriptionCreate,
    WebhookSubscriptionRead,
    WebhookSubscriptionUpdate,
)
from backend.modules.webhooks import (
    DuplicateSubscriptionError,
    InvalidPatternError,
    InvalidUrlError,
    SubscriptionNotFoundError,
    create_subscription,
    delete_subscription,
    get_subscription,
    list_subscriptions,
    rotate_secret,
    update_subscription,
)

router = APIRouter()


def _require_event_access(
    session: Session, user: AuthUser, project_id: Optional[uuid.UUID]
) -> None:
    """A subscription streams event payloads to a URL the caller chooses, so the
    caller must be able to read what it streams. A project subscription needs
    read access to that project; a tenant-wide one carries every project's
    activity and is administrator-only. ``tenant.integration.manage`` alone is
    grantable without any project access."""
    if project_id is None:
        require_administrator(user, action="subscribe to every project's events")
        return
    assert_project_tenant_visible(session, project_id)
    verify_project_capability(session, project_id, user, "project.read")


@router.post(
    "",
    response_model=WebhookSubscriptionRead,
    status_code=status.HTTP_201_CREATED,
)
def create(
    body: WebhookSubscriptionCreate,
    user: AuthUser = Depends(require_tenant_capability("tenant.integration.manage")),
) -> WebhookSubscriptionRead:
    """Register a new admin-managed subscription."""
    actor = parse_actor(user)
    with get_session() as session:
        _require_event_access(session, user, body.project_id)
        try:
            row = create_subscription(
                session,
                user_id=actor,
                tenant_id=get_tenant_id(),
                name=body.name,
                url=body.url,
                secret=body.secret,
                event_patterns=body.event_patterns,
                project_id=body.project_id,
                enabled=body.enabled,
            )
            session.commit()
            session.refresh(row)
        except DuplicateSubscriptionError as e:
            raise HTTPException(status_code=409, detail=str(e)) from e
        except (InvalidUrlError, InvalidPatternError, ValueError) as e:
            raise HTTPException(status_code=422, detail=str(e)) from e
    return _to_read(row)


@router.get("", response_model=list[WebhookSubscriptionRead])
def list_all(
    enabled_only: bool = Query(default=False),
    user_id: Optional[uuid.UUID] = Query(default=None),
    project_id: Optional[uuid.UUID] = Query(default=None),
    _admin: AuthUser = Depends(require_tenant_capability("tenant.integration.manage")),
) -> list[WebhookSubscriptionRead]:
    """Admin view of the caller's subscriptions (all of them for a system
    admin). Filters are AND-joined."""
    with get_session() as session:
        rows = list_subscriptions(
            session,
            user_id=user_id,
            project_id=project_id,
            tenant_id=get_tenant_id(),
            enabled_only=enabled_only,
        )
    return [_to_read(r) for r in rows]


@router.patch("/{subscription_id}", response_model=WebhookSubscriptionRead)
def patch(
    subscription_id: uuid.UUID,
    body: WebhookSubscriptionUpdate,
    user: AuthUser = Depends(require_tenant_capability("tenant.integration.manage")),
) -> WebhookSubscriptionRead:
    """Partial update. Any field with value ``None`` is left
    unchanged on the stored row."""
    with get_session() as session:
        try:
            existing = get_subscription(
                session, subscription_id=subscription_id, tenant_id=get_tenant_id()
            )
        except SubscriptionNotFoundError as e:
            raise HTTPException(status_code=404, detail="not found") from e
        # Re-pointing or re-enabling a subscription is choosing where its
        # events go, the same act as creating it.
        _require_event_access(session, user, existing.project_id)
        try:
            row = update_subscription(
                session,
                subscription_id=subscription_id,
                tenant_id=get_tenant_id(),
                name=body.name,
                url=body.url,
                secret=body.secret,
                event_patterns=body.event_patterns,
                enabled=body.enabled,
            )
            session.commit()
            session.refresh(row)
        except SubscriptionNotFoundError as e:
            raise HTTPException(status_code=404, detail="not found") from e
        except (InvalidUrlError, InvalidPatternError, ValueError) as e:
            raise HTTPException(status_code=422, detail=str(e)) from e
    return _to_read(row)


@router.delete("/{subscription_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove(
    subscription_id: uuid.UUID,
    _admin: AuthUser = Depends(require_tenant_capability("tenant.integration.manage")),
) -> None:
    """Permanently delete a subscription. 404 on missing so the
    endpoint doesn't double as an existence oracle."""
    with get_session() as session:
        try:
            delete_subscription(session, subscription_id=subscription_id, tenant_id=get_tenant_id())
            session.commit()
        except SubscriptionNotFoundError as e:
            raise HTTPException(status_code=404, detail="not found") from e


class RotateSecretResponse(BaseModel):
    """One-time response carrying the new signing secret.

    The plaintext is returned exactly once - the server stores
    only the encrypted form. Receivers must capture this value
    immediately; if it's lost, rotate again.
    """

    secret: str


@router.get("/event-types", response_model=WebhookEventTypesResponse)
async def list_event_types(
    _admin: AuthUser = Depends(require_tenant_capability("tenant.integration.manage")),
) -> WebhookEventTypesResponse:
    """Known webhook verbs and recommended glob patterns for admin form builders."""
    return WebhookEventTypesResponse(
        event_types=list(WEBHOOK_EVENT_TYPES),
        pattern_suggestions=list(WEBHOOK_PATTERN_SUGGESTIONS),
    )


@router.post(
    "/{subscription_id}/rotate-secret",
    response_model=RotateSecretResponse,
)
def rotate_subscription_secret(
    subscription_id: uuid.UUID,
    _admin: AuthUser = Depends(require_tenant_capability("tenant.integration.manage")),
) -> RotateSecretResponse:
    """Rotate the signing secret on an existing subscription."""
    with get_session() as session:
        try:
            plaintext = rotate_secret(
                session, subscription_id=subscription_id, tenant_id=get_tenant_id()
            )
            session.commit()
        except SubscriptionNotFoundError as e:
            raise HTTPException(status_code=404, detail="not found") from e
    return RotateSecretResponse(secret=plaintext)
