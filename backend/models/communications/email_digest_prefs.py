"""Per-user email digest cadence preference.

One row per user with a cadence in ``('daily', 'weekly', 'off')``.
Absence of a row means "no digest" — the worker only emails users
who opted in explicitly.

``last_sent_at`` is the scheduler's cursor. The digest worker picks
users whose cadence interval has elapsed since ``last_sent_at``
(or NULL = never sent), composes a digest from their unsent
``delivery=email`` notifications, and stamps ``last_sent_at`` at
the end of the run.

``test_mode`` short-circuits the SMTP send — the digest is
composed + ``sent_at`` stamps land on the notification rows +
``last_sent_at`` updates, but no email goes out. Lets operators
validate the render + pipeline without committing to a real mail
send in dev.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import CheckConstraint, Column, ForeignKey
from sqlmodel import Field, SQLModel, UniqueConstraint

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin

DIGEST_CADENCES: tuple[str, ...] = ("daily", "weekly", "off")


class EmailDigestPref(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    __tablename__ = "email_digest_prefs"
    __table_args__ = (
        UniqueConstraint("user_id", name="uq_email_digest_pref_user"),
        CheckConstraint(
            "cadence IN ('daily', 'weekly', 'off')",
            name="ck_email_digest_pref_cadence",
        ),
    )

    user_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
    )
    cadence: str = Field(max_length=16)
    test_mode: bool = Field(default=False)
    last_sent_at: Optional[datetime] = Field(default=None, index=True)
    last_error: Optional[str] = Field(default=None)


class EmailDigestPrefRead(SQLModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    user_id: uuid.UUID
    cadence: str
    test_mode: bool
    last_sent_at: Optional[datetime]
    last_error: Optional[str]
    created_at: datetime
    updated_at: datetime
