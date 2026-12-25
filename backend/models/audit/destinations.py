"""Audit event streaming destinations.

Operators configure zero or more HTTP webhook destinations that receive
a copy of every audit event. Payloads are HMAC-SHA256 signed with a
per-destination secret so the receiver can verify authenticity and
reject replays or spoofed requests.

Distinct from the `AuditLog` table itself: the DB write always succeeds
(or silently fails in the existing record_event path), and streaming is
a best-effort async delivery on top of that.

SIEM-oriented profiles (``kind``), event-type filtering
(``event_filter``), and Bearer-style auth headers (Splunk HEC, Datadog,
Elastic) build on top of the existing HMAC posture.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import Column, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin

# Supported destination kinds. Mirrored by the CHECK constraint in
# migration 0157 — adding a value here without widening the migration
# fails at INSERT.
KIND_GENERIC = "generic"
KIND_SPLUNK_HEC = "splunk_hec"
KIND_ELASTIC_ECS = "elastic_ecs"

ALL_KINDS = frozenset({KIND_GENERIC, KIND_SPLUNK_HEC, KIND_ELASTIC_ECS})


class AuditDestination(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """A single HTTP webhook destination to receive streamed audit events."""

    __tablename__ = "audit_destinations"

    name: str = Field(max_length=128, index=True)
    url: str = Field(max_length=2048)
    # HMAC secret used to sign the generic-kind payload. Operators
    # provide it on create; we return only the last 4 chars on reads
    # so it doesn't leak in logs. SIEM kinds (Splunk HEC, Elastic ECS)
    # use Bearer-style auth via auth_header_value below — operators
    # who set those can leave hmac_secret as a placeholder.
    hmac_secret: str = Field(max_length=256)
    enabled: bool = Field(default=True, index=True)

    # Payload format profile.
    # ``generic``      — JSON envelope + X-Lodge-Signature (HMAC).
    # ``splunk_hec``   — Splunk HTTP Event Collector shape.
    # ``elastic_ecs``  — Elastic Common Schema shape, ingestable by
    #                    Elastic, Datadog (logs API), Sumo, etc.
    kind: str = Field(default=KIND_GENERIC, max_length=24, index=True)

    # Optional list of event-type prefixes. NULL or empty
    # means "deliver every event" (firehose default).
    # Setting e.g. ``["auth.", "admin.", "dlp."]`` scopes the stream
    # to security-only events for SIEM ingestion.
    event_filter: Optional[list[str]] = Field(
        default=None,
        sa_column=Column(JSONB, nullable=True),
    )

    # Optional auth header for SIEM destinations that take
    # Bearer-style tokens instead of HMAC. The value is stored
    # Fernet-wrapped via the secrets-encryption layer at write time
    # (see :mod:`backend.enterprise.api.admin_audit_destinations`); on read it
    # is decrypted before being added to the outgoing request.
    auth_header_name: Optional[str] = Field(default=None, max_length=64)
    auth_header_value: Optional[str] = Field(default=None, max_length=2048)

    # Last-delivery telemetry, updated by the streaming worker.
    last_delivery_at: Optional[datetime] = Field(default=None)
    last_delivery_status: Optional[str] = Field(default=None, max_length=16)
    # "success" | "failure"
    last_delivery_http_code: Optional[int] = Field(default=None)
    last_error: Optional[str] = Field(default=None, sa_column=Column(Text))


class AuditDestinationCreate(SQLModel):
    name: str
    url: str
    hmac_secret: str
    enabled: bool = True
    kind: str = KIND_GENERIC
    event_filter: Optional[list[str]] = None
    auth_header_name: Optional[str] = None
    auth_header_value: Optional[str] = None


class AuditDestinationUpdate(SQLModel):
    name: Optional[str] = None
    url: Optional[str] = None
    hmac_secret: Optional[str] = None
    enabled: Optional[bool] = None
    kind: Optional[str] = None
    event_filter: Optional[list[str]] = None
    auth_header_name: Optional[str] = None
    auth_header_value: Optional[str] = None


class AuditDestinationRead(SQLModel):
    """Response shape for admin list/detail. Secrets are masked."""

    id: uuid.UUID
    created_at: datetime
    # NULL marks a deployment-level destination, shown read-only to tenant admins.
    tenant_id: Optional[uuid.UUID]
    name: str
    url: str
    hmac_secret_hint: str  # last 4 chars only
    enabled: bool
    kind: str
    event_filter: Optional[list[str]]
    # auth_header_value is NEVER returned (only the name + a
    # boolean for "is set"). Returning the encrypted value would
    # let an admin who can read the listing exfiltrate the SIEM
    # API key by inverting the wrapping.
    auth_header_name: Optional[str]
    auth_header_set: bool
    last_delivery_at: Optional[datetime]
    last_delivery_status: Optional[str]
    last_delivery_http_code: Optional[int]
    last_error: Optional[str]


def mask_secret(secret: str) -> str:
    """Return a display hint for the HMAC secret (last 4 chars only)."""
    if not secret:
        return ""
    if len(secret) <= 4:
        return "*" * len(secret)
    return "*" * (len(secret) - 4) + secret[-4:]


def matches_filter(event_type: str, filter_prefixes: Optional[list[Any]]) -> bool:
    """True if the event should be delivered given a destination's
    ``event_filter`` list.

    Semantics — picked for safe-by-default operator config:

    - ``None`` → deliver everything (firehose default).
    - ``[]`` (empty list) → deliver NOTHING. An admin who clears
      the filter intending to stop delivery shouldn't accidentally
      enable the firehose; an explicit empty list is the
      "temporarily quiet this destination" knob.
    - Non-empty list → deliver events whose ``event_type`` starts
      with at least one listed prefix. ``"admin."`` matches
      ``"admin.gdpr.export"``; ``"dlp.scan"`` matches both
      ``"dlp.scan"`` and ``"dlp.scan_disabled"``.

    Defensive against malformed filter rows: a non-list value (e.g.
    a hand-edited dict) falls back to "deliver everything" rather
    than raising, so a corrupted row can't kill the worker. Any
    non-string entry inside a list is skipped.
    """
    if filter_prefixes is None:
        return True
    if not isinstance(filter_prefixes, list):
        # Hand-edited row with a malformed type — treat as firehose
        # so the operator notices via the SIEM receiving unexpected
        # events, rather than via a silent-drop that's invisible.
        return True
    if not filter_prefixes:
        # Explicit empty list — operator paused this destination.
        return False
    for prefix in filter_prefixes:
        if isinstance(prefix, str) and event_type.startswith(prefix):
            return True
    return False


__all__ = [
    "ALL_KINDS",
    "KIND_ELASTIC_ECS",
    "KIND_GENERIC",
    "KIND_SPLUNK_HEC",
    "AuditDestination",
    "AuditDestinationCreate",
    "AuditDestinationRead",
    "AuditDestinationUpdate",
    "mask_secret",
    "matches_filter",
]
