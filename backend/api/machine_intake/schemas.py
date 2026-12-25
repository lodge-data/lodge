"""Request and response shapes for machine telemetry receiving."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel

HealthStatus = Literal[
    "healthy", "waiting", "quiet", "stalled", "disconnected", "failing", "throttled"
]


class EndpointHealthRead(BaseModel):
    status: HealthStatus
    detail: str
    transport: Literal["https_push", "mqtt"]
    token_prefix: str
    connection_state: str
    last_message_at: datetime | None
    last_flush_at: datetime | None
    last_connected_at: datetime | None
    last_error: str | None
    last_error_at: datetime | None
    messages_received: int
    messages_accepted: int
    messages_duplicate: int
    messages_ignored: int
    messages_rejected: int
    rejection_counts: dict[str, int]


class EndpointRead(BaseModel):
    """Where a gateway sends this connector's messages, and how receiving is going."""

    connector_id: uuid.UUID
    ingest_path: str
    health: EndpointHealthRead
    can_issue_token: bool


class GatewayTokenIssued(BaseModel):
    connector_id: uuid.UUID
    # Shown once. Only its hash is stored.
    token: str
    token_prefix: str
    ingest_path: str


class RejectedMessageRead(BaseModel):
    received_at: datetime
    topic: str
    transport: Literal["mqtt", "http"]
    disposition: Literal["ignored", "rejected"]
    code: str


class MessageReceipt(BaseModel):
    index: int
    message_key: str
    status: Literal["accepted", "duplicate", "ignored", "rejected"]
    code: str | None = None


class IngestReceipt(BaseModel):
    received: int
    accepted: int
    duplicate: int
    ignored: int
    rejected: int
    results: list[MessageReceipt]
