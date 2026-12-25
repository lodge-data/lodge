"""Outbound alert-routing channels.

One row per configured webhook destination. Operators wire the URL
to PagerDuty Events API, Opsgenie webhook, Slack incoming-webhook,
generic HTTP endpoint, or whatever their oncall stack accepts —
the payload shape is the same JSON on the wire regardless of
destination.

A separate :class:`AlertDelivery` row records each fire attempt
and provides the dedup fingerprint so a failing scheduled task
that keeps failing on every tick doesn't page the oncall engineer
every 2 minutes. The fingerprint is `task_name:hash(last_error)`;
when either changes, a new alert is allowed to fire.

Distinct from :mod:`backend.modules.webhooks`: that
module is user-defined webhooks receiving domain-event streams.
This module is operator-only outbound alerts for ops/oncall.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlmodel import Field, SQLModel, UniqueConstraint

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin

SEVERITY_INFO = "info"
SEVERITY_WARNING = "warning"
SEVERITY_CRITICAL = "critical"

# Ordering used by the dispatcher to decide which channels receive
# an alert of a given severity. A channel with ``min_severity=warning``
# receives warnings and criticals but not info.
_SEVERITY_RANK = {
    SEVERITY_INFO: 0,
    SEVERITY_WARNING: 1,
    SEVERITY_CRITICAL: 2,
}


def severity_rank(level: str) -> int:
    """Internal helper — returns 0 for unknown values (fail-open so
    a typo in a future severity doesn't silently suppress every
    alert). Callers should validate at the write boundary."""
    return _SEVERITY_RANK.get(level, 0)


class AlertChannel(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """One outbound webhook destination for operator alerts."""

    __tablename__ = "alert_channels"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "name",
            name="uq_alert_channel_name",
            postgresql_nulls_not_distinct=True,
        ),
    )

    name: str = Field(max_length=128)
    url: str = Field(max_length=2048)
    enabled: bool = Field(default=True)
    # Minimum severity threshold — alerts below this level are not
    # sent to this channel. Default info = "receive everything."
    min_severity: str = Field(default=SEVERITY_INFO, max_length=16)
    # Optional bearer token / PagerDuty routing key / Opsgenie
    # API key. Stored as Fernet ciphertext (see
    # :func:`backend.modules.alerting.service.encrypt_token`).
    # The dispatcher threads it into an ``Authorization: Bearer ...``
    # header (or `X-PagerDuty-Integration-Key`-style custom header
    # if ``auth_header_name`` is set). Null = no auth.
    auth_token_encrypted: Optional[str] = Field(default=None, max_length=2048)
    auth_header_name: Optional[str] = Field(default=None, max_length=64)
    description: Optional[str] = Field(default=None, max_length=512)
    created_by: Optional[uuid.UUID] = Field(default=None, foreign_key="users.id")


class AlertDelivery(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """One delivery attempt. Also serves as the dedup ledger: the
    dispatcher looks up the most recent row with the same
    ``(channel_id, fingerprint)`` and skips if it was delivered
    recently enough."""

    __tablename__ = "alert_deliveries"

    channel_id: uuid.UUID = Field(foreign_key="alert_channels.id", index=True)
    # task_name + hash(last_error) — stable across replays of the
    # same failure, different when the error message changes.
    fingerprint: str = Field(max_length=128, index=True)
    severity: str = Field(max_length=16)
    sent_at: Optional[datetime] = Field(default=None)
    status_code: Optional[int] = Field(default=None)
    error: Optional[str] = Field(default=None, max_length=512)


class AlertChannelCreate(SQLModel):
    name: str = Field(max_length=128)
    url: str = Field(max_length=2048)
    enabled: bool = True
    min_severity: str = Field(default=SEVERITY_INFO, max_length=16)
    auth_token: Optional[str] = Field(default=None, max_length=1024)
    auth_header_name: Optional[str] = Field(default=None, max_length=64)
    description: Optional[str] = Field(default=None, max_length=512)


class AlertChannelUpdate(SQLModel):
    """Patch shape — every field optional, ``unset`` leaves stored
    value alone. ``auth_token=None`` means "clear the token"; to
    leave the token untouched, omit the field entirely."""

    name: Optional[str] = Field(default=None, max_length=128)
    url: Optional[str] = Field(default=None, max_length=2048)
    enabled: Optional[bool] = None
    min_severity: Optional[str] = Field(default=None, max_length=16)
    auth_token: Optional[str] = Field(default=None, max_length=1024)
    auth_header_name: Optional[str] = Field(default=None, max_length=64)
    description: Optional[str] = Field(default=None, max_length=512)


class AlertDeliveryRead(SQLModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    channel_id: uuid.UUID
    fingerprint: str
    severity: str
    sent_at: Optional[datetime]
    status_code: Optional[int]
    error: Optional[str]
    created_at: datetime


class AlertChannelRead(SQLModel):
    """Response payload — never carries the auth token. Operators
    rotate via PATCH when they need to change the token; there's
    no read path that re-surfaces plaintext."""

    model_config = {"from_attributes": True}

    id: uuid.UUID
    name: str
    url: str
    enabled: bool
    min_severity: str
    auth_header_name: Optional[str]
    has_auth_token: bool = False  # populated by the endpoint
    description: Optional[str]
    created_at: datetime
    updated_at: datetime
    last_delivery: Optional[AlertDeliveryRead] = None
