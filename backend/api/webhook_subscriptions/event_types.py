"""Webhook event type metadata for admin form builders."""

from __future__ import annotations

from pydantic import BaseModel

from backend.modules.events.registry import (
    webhook_event_specs,
    webhook_pattern_suggestions,
)


class WebhookEventTypeOption(BaseModel):
    value: str
    label: str
    description: str


class WebhookEventTypesResponse(BaseModel):
    event_types: list[WebhookEventTypeOption]
    pattern_suggestions: list[WebhookEventTypeOption]


WEBHOOK_EVENT_TYPES: tuple[WebhookEventTypeOption, ...] = tuple(
    WebhookEventTypeOption(
        value=spec.verb,
        label=spec.label,
        description=spec.description,
    )
    for spec in webhook_event_specs()
)

WEBHOOK_PATTERN_SUGGESTIONS: tuple[WebhookEventTypeOption, ...] = tuple(
    WebhookEventTypeOption(
        value=spec.value,
        label=spec.label,
        description=spec.description,
    )
    for spec in webhook_pattern_suggestions()
)
