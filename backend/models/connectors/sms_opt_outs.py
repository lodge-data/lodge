"""Recipients who told a sender to stop texting them, as Twilio reports it."""

import uuid
from datetime import datetime

from sqlalchemy import Column, DateTime, UniqueConstraint
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, UUIDMixin, utcnow


class SmsOptOut(UUIDMixin, TenantMixin, SQLModel, table=True):
    """One phone number's current consent state for one sending identity.

    ``sender`` is the messaging service SID or the from-number a connection
    sends with: carriers and Twilio honor STOP per sender, so the same person
    can be opted out of one sender and reachable from another.
    """

    __tablename__ = "sms_opt_outs"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "sender",
            "phone_number",
            name="uq_sms_opt_out_recipient",
            postgresql_nulls_not_distinct=True,
        ),
    )

    sender: str = Field(max_length=64)
    phone_number: str = Field(max_length=32)
    opted_out: bool
    # The keyword or provider signal that set this state: STOP, START, or the
    # Twilio error code that reported the recipient unreachable for that reason.
    reason: str = Field(max_length=64)
    connector_id: uuid.UUID | None = Field(
        default=None, foreign_key="connector_configs.id", ondelete="SET NULL"
    )
    updated_at: datetime = Field(
        default_factory=utcnow, sa_column=Column(DateTime(timezone=True), nullable=False)
    )
