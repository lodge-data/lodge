"""Draft config schema for the notification pipeline node."""

from __future__ import annotations

from backend.modules.communications.email_sender import EMAIL_PROVIDERS
from backend.modules.managed_pipelines.typed_io import UPSTREAM_KEY

NOTIFICATION_DRAFT_SCHEMA = {
    "type": "object",
    "properties": {
        "channel_id": {
            "type": "string",
            "format": "uuid",
            "title": "Alert channel",
            "description": "Also post the alert to this channel.",
            "x-lodge-picker": "alert_channel",
            "x-lodge-visible-when": {"destination": ["in_app"]},
        },
        "severity": {
            "type": "string",
            "enum": ["info", "warning", "critical"],
            "default": "info",
        },
        "message_template": {"type": "string"},
        "subject": {"type": "string", "x-lodge-visible-when": {"destination": ["email"]}},
        "delivery_destination": {
            "type": "string",
            "x-lodge-visible-when": {"destination": ["email", "slack"]},
            "title": "Send to",
            "description": (
                "Email address, or for Slack a channel ID (C…), Slack user ID, or email."
            ),
        },
        "destination": {"type": "string", "enum": ["in_app", "email", "slack"]},
        "copy_recipients": {
            "type": "array",
            "items": {"type": "string"},
            "title": "Copy",
            "description": "Slack user IDs or emails to @mention in the message.",
            "x-lodge-visible-when": {"destination": ["slack"]},
        },
        "from_address": {
            "type": "string",
            "x-lodge-visible-when": {"destination": ["email"]},
        },
        "reply_to": {"type": "string", "x-lodge-visible-when": {"destination": ["email"]}},
        "provider": {
            "type": "string",
            "enum": list(EMAIL_PROVIDERS),
            "x-lodge-visible-when": {"destination": ["email"]},
        },
        "connector_id": {
            "type": "string",
            "format": "uuid",
            "title": "Connection",
            "x-lodge-picker": "notification_connection",
            "x-lodge-visible-when": {"destination": ["email", "slack"]},
        },
        "configuration_required": {"type": "boolean"},
        "missing_config": {"type": "string"},
        "review_required": {"type": "boolean", "default": True},
        UPSTREAM_KEY: {"type": "string"},
    },
}
