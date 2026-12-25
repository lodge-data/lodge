"""Gmail messages as one keyed Lodge table, written in bounded batches.

Each row holds a message's headers, labels, and Gmail's short snippet. Bodies
stay in the thread documents; the table never carries them.
"""

from __future__ import annotations

import html
import json
from datetime import datetime, timezone
from email.utils import getaddresses
from typing import Any, Callable
from urllib.parse import quote

from backend.core.connectors.sources.gmail.config import _json_list
from backend.core.connectors.sources.tabular_sync import (
    _row_estimated_json_bytes,
    commit_tabular_table,
)

GMAIL_MESSAGES_DISPLAY_NAME = "Gmail messages"
GMAIL_MESSAGES_SOURCE_PATH = "gmail:messages"
GMAIL_MESSAGES_KEY_COLUMNS = ["message_id"]
_GMAIL_THREAD_URL = "https://mail.google.com/mail/u/0/#all/"
# Upsert batches stay small enough that a mailbox of any size never sits in
# memory, and large enough that a big mailbox is not thousands of commits.
# Rows carry no bodies, so a full batch is a few megabytes at most.
_FLUSH_ROWS = 5000
_FLUSH_BYTES = 4 * 1024 * 1024


def message_rows(thread: dict[str, Any]) -> list[dict[str, Any]]:
    """One table row per message in a ``threads.get`` response."""
    thread_id = str(thread.get("id") or "")
    return [
        _message_row(message, thread_id=thread_id)
        for message in _json_list(thread.get("messages"))
        if isinstance(message, dict)
    ]


def _message_row(message: dict[str, Any], *, thread_id: str) -> dict[str, Any]:
    message_id = message.get("id")
    if not isinstance(message_id, str) or not message_id:
        raise ValueError(f"Gmail returned a message without an ID in thread {thread_id!r}")
    message_thread_id = str(message.get("threadId") or thread_id)
    headers = _header_values(message)
    from_name, from_email = _first_address(headers.get("from", []))
    label_ids = [label for label in _json_list(message.get("labelIds")) if isinstance(label, str)]
    subject = headers.get("subject", [])
    snippet = message.get("snippet")
    return {
        "message_id": message_id,
        "thread_id": message_thread_id,
        "internal_date": _internal_date_iso(message.get("internalDate")),
        "from_email": from_email,
        "from_name": from_name,
        "to_emails": json.dumps(_addresses(headers.get("to", []))),
        "cc_emails": json.dumps(_addresses(headers.get("cc", []))),
        "subject": subject[0] if subject else None,
        "label_ids": json.dumps(label_ids),
        "is_sent": "SENT" in label_ids,
        "snippet": html.unescape(snippet) if isinstance(snippet, str) and snippet else None,
        "permalink": f"{_GMAIL_THREAD_URL}{quote(message_thread_id, safe='')}",
    }


def _header_values(message: dict[str, Any]) -> dict[str, list[str]]:
    """Every value of each top-level header, keyed by lowercase header name."""
    payload = message.get("payload")
    headers = payload.get("headers") if isinstance(payload, dict) else None
    values: dict[str, list[str]] = {}
    for header in _json_list(headers):
        if not isinstance(header, dict):
            continue
        name, value = header.get("name"), header.get("value")
        if isinstance(name, str) and isinstance(value, str):
            values.setdefault(name.lower(), []).append(value.strip())
    return values


def _addresses(header_values: list[str]) -> list[str]:
    """Lowercased addresses in header order, each listed once."""
    normalized = (address.strip().lower() for _, address in getaddresses(header_values))
    return list(dict.fromkeys(address for address in normalized if address))


def _first_address(header_values: list[str]) -> tuple[str | None, str | None]:
    for name, address in getaddresses(header_values):
        if address.strip():
            return (name.strip() or None), address.strip().lower()
    return None, None


def _internal_date_iso(value: Any) -> str | None:
    """Gmail's ``internalDate`` (epoch milliseconds) as a UTC ISO timestamp."""
    if isinstance(value, bool):
        return None
    try:
        moment = datetime.fromtimestamp(int(value) / 1000, tz=timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError):
        return None
    return moment.isoformat()


class GmailMessageTable:
    """Buffers message rows and upserts them by message ID in bounded batches."""

    def __init__(self) -> None:
        self._rows: dict[str, dict[str, Any]] = {}
        self._buffered_bytes = 0
        self._table: dict[str, Any] = {}
        self._session_factory: Callable[[], Any] | None = None
        self._connector: Any = None

    def bind(self, *, session_factory: Callable[[], Any], connector: Any) -> None:
        self._session_factory, self._connector = session_factory, connector

    def add_thread(self, thread: dict[str, Any]) -> None:
        for row in message_rows(thread):
            self._rows[row["message_id"]] = row
            self._buffered_bytes += _row_estimated_json_bytes(row)

    @property
    def full(self) -> bool:
        return len(self._rows) >= _FLUSH_ROWS or self._buffered_bytes >= _FLUSH_BYTES

    def flush(self) -> None:
        if not self._rows:
            return
        if self._session_factory is None:
            raise RuntimeError("Gmail connector runtime must be bound before writing messages")
        rows = list(self._rows.values())
        summary = commit_tabular_table(
            session_factory=self._session_factory,
            connector=self._connector,
            rows=rows,
            display_name=GMAIL_MESSAGES_DISPLAY_NAME,
            source_path=GMAIL_MESSAGES_SOURCE_PATH,
            key_columns=GMAIL_MESSAGES_KEY_COLUMNS,
        )
        self._rows, self._buffered_bytes = {}, 0
        self._table = {
            **summary,
            "rows": self._table.get("rows", 0) + len(rows),
            "batches": self._table.get("batches", 0) + 1,
        }

    def summary(self) -> dict[str, Any]:
        return dict(self._table)


__all__ = [
    "GMAIL_MESSAGES_DISPLAY_NAME",
    "GMAIL_MESSAGES_SOURCE_PATH",
    "GmailMessageTable",
    "message_rows",
]
