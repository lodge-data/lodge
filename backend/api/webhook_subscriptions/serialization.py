"""Serialization helpers for webhook subscription rows."""

from __future__ import annotations

from backend.models.communications.webhook_subscriptions import (
    WebhookSubscription,
    WebhookSubscriptionRead,
)


def _to_read(row: WebhookSubscription) -> WebhookSubscriptionRead:
    return WebhookSubscriptionRead(
        id=row.id,
        user_id=row.user_id,
        project_id=row.project_id,
        name=row.name,
        url=row.url,
        event_patterns=list(row.event_patterns or []),
        enabled=row.enabled,
        last_delivered_at=row.last_delivered_at,
        last_error=row.last_error,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )
