"""Source identifier coercion helpers for ontology extraction agents."""

from __future__ import annotations

import uuid


def coerce_document_uuid(raw: str | None) -> uuid.UUID | None:
    if not raw:
        return None
    try:
        parsed = uuid.UUID(str(raw))
    except (TypeError, ValueError):
        return None
    if parsed.int == 0:
        return None
    return parsed


def coerce_chunk_uuid(raw: object) -> uuid.UUID | None:
    if raw is None or isinstance(raw, uuid.UUID):
        return raw
    try:
        return uuid.UUID(str(raw))
    except (TypeError, ValueError):
        return None
