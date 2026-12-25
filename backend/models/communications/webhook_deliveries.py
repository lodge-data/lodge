"""Append-only log of webhook delivery attempts.

One row per (subscription_id, event_id) dispatch. Retries
overwrite ``attempt_count`` + ``last_status_code`` + ``sent_at``
on the SAME row rather than inserting a second — we want a
fixed-size history per (sub, event) for admin review, not a
per-retry fanout. The in-progress vs terminal state is derived:

- ``sent_at IS NULL``                  → pending (never tried or
                                          retrying)
- ``sent_at IS NOT NULL, code 2xx``    → terminal success
- ``sent_at IS NOT NULL, code 4xx``    → terminal client error
                                          (don't retry)
- ``sent_at IS NULL, attempt_count
  >= MAX_ATTEMPTS``                    → poisoned — admin may
                                          force-retry from the UI.

Persisted even after the referenced subscription or event is
deleted — CASCADE would lose the audit trail that a failed
delivery happened. ``event_id`` is SET NULL on event delete
(domain_events retention may prune old rows); ``subscription_id``
is SET NULL on sub delete so delivery history outlives the row.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import Column, Index, Text, UniqueConstraint
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin


class WebhookDelivery(UUIDMixin, TenantMixin, TimestampMixin, SQLModel, table=True):
    """One dispatch attempt (coalesced across retries on the same
    sub/event pair)."""

    __tablename__ = "webhook_deliveries"
    __table_args__ = (
        # Idempotency key: one row per (subscription, event) so
        # the dispatcher can safely re-run on overlap without
        # double-POSTing. ``INSERT ... ON CONFLICT DO NOTHING``
        # on this index lets the sweeper pick up "new since last
        # run" without explicit bookkeeping.
        UniqueConstraint(
            "subscription_id",
            "event_id",
            name="uq_webhook_delivery_sub_event",
        ),
        # Admin review path: "latest deliveries for this sub" —
        # composite index on (sub, created_at DESC) matches the
        # listing query.
        Index(
            "ix_webhook_delivery_sub_created",
            "subscription_id",
            "created_at",
        ),
        # Sweeper-facing index for "pending rows that haven't
        # succeeded yet" — rare but supports admin retry UX.
        Index(
            "ix_webhook_delivery_pending",
            "sent_at",
            "attempt_count",
        ),
    )

    # FK with SET NULL on parent delete so delivery history
    # survives sub + event purges. Nullable by column spec for the
    # same reason.
    subscription_id: Optional[uuid.UUID] = Field(default=None, nullable=True)
    event_id: Optional[uuid.UUID] = Field(default=None, nullable=True)

    # Denormalized URL at delivery time — the sub's url may change
    # post-dispatch and we want the history to show what URL the
    # POST actually hit.
    url: str = Field(max_length=2048)

    # Number of attempts made against this row. Incremented by the
    # worker on each retry; capped at ``MAX_SEND_ATTEMPTS`` (see
    # dispatcher module) to bound poisoning risk.
    attempt_count: int = Field(default=0)

    # Last HTTP status code the receiver returned. ``None`` when
    # no attempt has landed (including when the request failed at
    # the transport layer — DNS / connect / timeout — and we
    # never got a response line).
    last_status_code: Optional[int] = Field(default=None)

    # Full diagnostic for the last failure. NULL when the last
    # attempt succeeded or the row is pending.
    last_error: Optional[str] = Field(default=None, sa_column=Column(Text))

    # Terminal success/failure timestamp. The dispatcher stamps
    # this when:
    #   (a) a 2xx came back   → row becomes terminal-success
    #   (b) a 4xx came back   → row becomes terminal-failure
    #                            (4xx means the recipient rejected
    #                            our payload; retrying won't change
    #                            that)
    # 5xx and network errors leave ``sent_at`` NULL so the next
    # sweeper tick retries.
    sent_at: Optional[datetime] = Field(default=None)
