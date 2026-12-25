"""Keyset cursor encode/decode for the projection-run list."""

from __future__ import annotations

import base64
import binascii
import uuid
from datetime import datetime

from fastapi import HTTPException
from fastapi import status as http_status

from backend.models.knowledge.ontology_projections import OntologyProjectionRun


def encode_projection_run_cursor(row: OntologyProjectionRun) -> str:
    raw = f"{row.started_at.isoformat()}|{row.id}"
    return base64.urlsafe_b64encode(raw.encode()).decode()


def decode_projection_run_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    try:
        raw = base64.urlsafe_b64decode(cursor.encode()).decode()
        started_raw, _, id_raw = raw.partition("|")
        return datetime.fromisoformat(started_raw), uuid.UUID(id_raw)
    except (ValueError, binascii.Error, UnicodeDecodeError) as exc:
        raise HTTPException(
            status_code=http_status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="cursor is not a valid projection-run cursor",
        ) from exc
