"""Shared serializer types and JSON helpers for lineage bundle export."""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable

from sqlmodel import Session

from backend.models.communications.conversations import INTERNAL_MESSAGE_METADATA_KEYS


@dataclass(frozen=True)
class SerializedAsset:
    """A single asset's canonical content + extension.

    ``extension`` includes the leading dot (e.g. ``".txt"``). The
    packaging layer composes ``<kind>/<asset_id><extension>`` for the
    in-ZIP path. ``content`` is the raw bytes written to that file.
    """

    extension: str
    content: bytes


class SerializeError(RuntimeError):
    """Raised when an asset's canonical content can't be materialized
    in the current runtime (for example, source content is missing).
    The packaging layer catches this and emits an error stub so the
    bundle still has a file per asset."""


# Type alias for serializer functions: (session, asset_row) → bytes.
Serializer = Callable[[Session, Any], SerializedAsset]


def _json_bytes(payload: dict[str, Any]) -> bytes:
    return json.dumps(payload, indent=2, sort_keys=True, default=_json_default).encode("utf-8")


def _json_default(value: Any) -> Any:
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    raise TypeError(f"non-serializable type {type(value).__name__}")


def _maybe_str(value: Any) -> str | None:
    return str(value) if value is not None else None


def _enum_value(value: Any) -> str | None:
    if value is None:
        return None
    return value.value if hasattr(value, "value") else str(value)


def _conversation_message_metadata(metadata: dict[str, Any] | None) -> dict[str, Any] | None:
    """Return exportable message metadata without duplicating full
    internal prompt history.

    ``metadata_json["full_messages"]`` can contain the entire system
    prompt, tool call arguments, and tool outputs. The persisted
    messages table already provides the user-visible transcript, so the
    bundle records that the field existed while omitting the nested copy.
    Other structured metadata remains available for audit.
    """
    if not isinstance(metadata, dict):
        return None
    exported = {
        key: value for key, value in metadata.items() if key not in INTERNAL_MESSAGE_METADATA_KEYS
    }
    if "full_messages" in metadata:
        exported["full_messages_omitted"] = True
    if "model_session_state" in metadata:
        exported["model_session_state_omitted"] = True
    return exported or None


def _row_to_dict(row: Any) -> dict[str, Any]:
    """Best-effort SQLModel → dict. Uses model_dump() when available;
    otherwise falls back to extracting public attributes via __dict__.
    Sanitized for JSON serialization via ``_json_default``."""
    if hasattr(row, "model_dump"):
        out = row.model_dump()
    else:
        out = {k: v for k, v in row.__dict__.items() if not k.startswith("_")}
    # Pre-stringify UUIDs + datetimes so json.dumps doesn't need to
    # hit _json_default for nested dict keys.
    return json.loads(json.dumps(out, default=_json_default))
