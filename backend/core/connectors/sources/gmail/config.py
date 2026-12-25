"""Configuration helpers for the Gmail source."""

from __future__ import annotations

from typing import Any

from backend.core.connectors.sources.spec import SECRET_MARKER

_GMAIL_BASE = "https://gmail.googleapis.com/gmail/v1/users/me"
_THREAD_PAGE_SIZE = 100
_PREVIEW_THREAD_LIMIT = 10
_DOCUMENT_TITLE_LIMIT = 180
SYNC_SCOPE_MAILBOX = "mailbox"
SYNC_SCOPE_OUTBOX_THREADS = "outbox_threads"
_VALID_SYNC_SCOPES = frozenset({SYNC_SCOPE_MAILBOX, SYNC_SCOPE_OUTBOX_THREADS})

_CONFIG_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "sync_scope": {
            "type": "string",
            "title": "Sync scope",
            "enum": [SYNC_SCOPE_MAILBOX, SYNC_SCOPE_OUTBOX_THREADS],
            "default": SYNC_SCOPE_MAILBOX,
            "description": (
                "Sync matching threads across the mailbox, or only inbound replies "
                "for emails sent from this project's outbox."
            ),
        },
        "query": {
            "type": "string",
            "title": "Search query",
            "description": (
                "Optional Gmail search syntax applied to thread sync, "
                "for example newer_than:30d, label:inbox, or from:alice@example.com."
            ),
        },
        "label_ids": {
            "type": "array",
            "title": "Label IDs",
            "description": (
                "Optional Gmail label IDs to sync, such as INBOX, SENT, "
                "CATEGORY_PERSONAL, or Label_123. Leave empty for all labels."
            ),
            "items": {"type": "string"},
        },
        "include_spam_trash": {
            "type": "boolean",
            "title": "Include Spam and Trash",
            "description": "Include Spam and Trash when listing Gmail threads.",
            "default": False,
        },
        "max_threads": {
            "type": "integer",
            "title": "Thread limit",
            "description": (
                "Optional cap on Gmail threads read per sync. Leave empty to read every "
                "matching thread."
            ),
            "minimum": 1,
        },
    },
}

_CREDENTIALS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "title": "Authentication",
    "properties": {
        "refresh_token": {
            "type": "string",
            "title": "Gmail refresh token",
            "description": (
                "OAuth2 refresh token scoped to gmail.readonly + gmail.send "
                "(this account can send mail from pipelines)."
            ),
            SECRET_MARKER: True,
        },
        "access_token": {
            "type": "string",
            "title": "Gmail access token",
            "description": "Short-lived OAuth2 bearer token scoped to gmail.readonly + gmail.send.",
            SECRET_MARKER: True,
        },
    },
}


def _parse_optional_string(value: Any, *, field_name: str) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a string")
    return value.strip()


def _parse_sync_scope(value: Any) -> str:
    if value is None or value == "":
        return SYNC_SCOPE_MAILBOX
    if not isinstance(value, str):
        raise ValueError("sync_scope must be a string")
    normalized = value.strip()
    if not normalized:
        return SYNC_SCOPE_MAILBOX
    if normalized not in _VALID_SYNC_SCOPES:
        raise ValueError(
            f"sync_scope must be one of {SYNC_SCOPE_MAILBOX!r} or {SYNC_SCOPE_OUTBOX_THREADS!r}"
        )
    return normalized


def _parse_label_ids(value: Any) -> list[str]:
    if value is None or value == "":
        return []
    if isinstance(value, str):
        raw_items = value.replace("\n", ",").split(",")
    elif isinstance(value, list):
        raw_items = value
    else:
        raise ValueError("label_ids must be a list of strings")

    label_ids: list[str] = []
    for item in raw_items:
        if not isinstance(item, str):
            raise ValueError("label_ids must be a list of strings")
        label_id = item.strip()
        if label_id and label_id not in label_ids:
            label_ids.append(label_id)
    if len(label_ids) > 50:
        raise ValueError("label_ids can contain at most 50 labels")
    return label_ids


def _parse_bool(value: Any, *, field_name: str) -> bool:
    if isinstance(value, bool):
        return value
    raise ValueError(f"{field_name} must be a boolean")


def _parse_max_threads(value: Any) -> int | None:
    """The configured thread cap, or ``None`` to read every matching thread."""
    if isinstance(value, bool):
        raise ValueError("max_threads must be an integer")
    if value is None or value == "":
        return None
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("max_threads must be an integer") from exc
    if parsed < 1:
        raise ValueError("max_threads must be at least 1")
    return parsed


def _parse_int_or_default(value: Any, *, default: int) -> int:
    if isinstance(value, bool):
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _json_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []
