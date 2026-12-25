"""Request schemas for realtime collaboration routes."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

RealtimeAuditVerb = Literal[
    "realtime.connection.join",
    "realtime.connection.disconnect",
    "realtime.document.store_failed",
]


class RealtimeAuditEventCreate(BaseModel):
    token: str
    verb: RealtimeAuditVerb
    socket_id: str | None = Field(default=None, max_length=128)
    clients_count: int | None = Field(default=None, ge=0, le=100_000)
    error_message: str | None = Field(default=None, max_length=512)
