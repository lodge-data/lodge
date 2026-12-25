"""Webhook delivery history and retry routes."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlmodel import Session, col, select

from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import assert_row_tenant_visible, get_session
from backend.core.auth.base import AuthUser
from backend.models.communications.webhook_deliveries import WebhookDelivery
from backend.models.communications.webhook_subscriptions import WebhookSubscription


class WebhookDeliveryRead(BaseModel):
    """Admin-facing view of one delivery attempt row."""

    id: uuid.UUID
    subscription_id: Optional[uuid.UUID]
    event_id: Optional[uuid.UUID]
    url: str
    attempt_count: int
    last_status_code: Optional[int]
    last_error: Optional[str]
    sent_at: Optional[datetime]
    created_at: datetime
    updated_at: datetime
    status: str


def _derive_status(row: WebhookDelivery) -> str:
    """Map (sent_at, last_status_code, attempt_count) to a label."""
    from backend.modules.webhooks.dispatcher import MAX_SEND_ATTEMPTS

    if row.sent_at is not None:
        if row.last_status_code and 200 <= row.last_status_code < 300:
            return "sent"
        return "failed"
    if row.attempt_count >= MAX_SEND_ATTEMPTS:
        return "poisoned"
    return "pending"


def _to_delivery_read(row: WebhookDelivery) -> WebhookDeliveryRead:
    return WebhookDeliveryRead(
        id=row.id,
        subscription_id=row.subscription_id,
        event_id=row.event_id,
        url=row.url,
        attempt_count=row.attempt_count,
        last_status_code=row.last_status_code,
        last_error=row.last_error,
        sent_at=row.sent_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
        status=_derive_status(row),
    )


router = APIRouter()


@router.get(
    "/{subscription_id}/deliveries",
    response_model=list[WebhookDeliveryRead],
)
def list_deliveries(
    subscription_id: uuid.UUID,
    limit: int = Query(default=50, ge=1, le=500),
    _admin: AuthUser = Depends(require_tenant_capability("tenant.integration.manage")),
) -> list[WebhookDeliveryRead]:
    """Recent delivery attempts for a subscription, newest-first."""
    with get_session() as session:
        sub = session.get(WebhookSubscription, subscription_id)
        if sub is None:
            raise HTTPException(status_code=404, detail="subscription not found")
        assert_row_tenant_visible(sub.tenant_id, detail="subscription not found")
        rows = list(
            session.scalars(
                select(WebhookDelivery)
                .where(WebhookDelivery.subscription_id == subscription_id)
                .order_by(col(WebhookDelivery.created_at).desc())
                .limit(limit)
            ).all()
        )
    return [_to_delivery_read(r) for r in rows]


def _assert_delivery_tenant_visible(session: Session, row: WebhookDelivery) -> None:
    """404 a tenant-scoped caller reaching a delivery whose subscription is
    in another tenant (or deployment-level). An orphaned delivery (deleted
    subscription) has no tenant to prove and is refused for tenant callers."""
    sub = (
        session.get(WebhookSubscription, row.subscription_id)
        if row.subscription_id is not None
        else None
    )
    assert_row_tenant_visible(
        sub.tenant_id if sub is not None else None, detail="delivery not found"
    )


retry_router = APIRouter(prefix="/webhook-deliveries", tags=["webhooks"])


@retry_router.post("/{delivery_id}/retry", response_model=WebhookDeliveryRead)
def retry_delivery(
    delivery_id: uuid.UUID,
    _admin: AuthUser = Depends(require_tenant_capability("tenant.integration.manage")),
) -> WebhookDeliveryRead:
    """Reset a terminal delivery row so the scheduler can retry it."""
    with get_session() as session:
        row = session.get(WebhookDelivery, delivery_id)
        if row is None:
            raise HTTPException(status_code=404, detail="delivery not found")
        _assert_delivery_tenant_visible(session, row)
        if row.subscription_id is None or row.event_id is None:
            raise HTTPException(
                status_code=404,
                detail="delivery references a deleted subscription or event",
            )
        row.sent_at = None
        row.attempt_count = 0
        row.last_error = None
        session.add(row)
        session.commit()
        session.refresh(row)
    return _to_delivery_read(row)
