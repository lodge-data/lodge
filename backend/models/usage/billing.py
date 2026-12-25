"""Monthly tenant invoices, the allowance alerts already sent, Stripe events applied, and
Microsoft Marketplace subscriptions and the operations applied to them."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import UUIDMixin, utcnow


class TenantInvoice(UUIDMixin, SQLModel, table=True):
    """One tenant's rated usage for one calendar month.

    A draft is recomputed on demand; finalizing freezes its lines. Amounts are
    integer micro-USD so rating never accumulates float error.
    """

    __tablename__ = "tenant_invoices"
    __table_args__ = (
        UniqueConstraint("tenant_id", "period_start", name="uq_tenant_invoice_period"),
        CheckConstraint("status IN ('draft','finalized')", name="ck_tenant_invoice_status"),
        CheckConstraint(
            "payment_status IN ('none','deferred','open','paid','failed','void')",
            name="ck_tenant_invoice_payment_status",
        ),
        Index(
            "ix_tenant_invoices_stripe_invoice",
            "stripe_invoice_id",
            postgresql_where=text("stripe_invoice_id IS NOT NULL"),
        ),
    )

    tenant_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    )
    period_start: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))
    period_end: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))
    status: str = Field(default="draft", max_length=16)
    total_microusd: int = Field(sa_column=Column(BigInteger, nullable=False))
    lines: list[dict[str, Any]] = Field(sa_column=Column(JSONB, nullable=False))
    unsettled: list[dict[str, Any]] = Field(
        default_factory=list, sa_column=Column(JSONB, nullable=False)
    )
    generated_at: datetime = Field(
        default_factory=utcnow, sa_column=Column(DateTime(timezone=True), nullable=False)
    )
    finalized_at: datetime | None = Field(default=None, sa_column=Column(DateTime(timezone=True)))
    finalized_by: str | None = Field(default=None, max_length=320)
    # Stripe collection. ``none``: nothing to charge (a zero invoice, or a
    # tenant billed by an operator). ``deferred``: under the minimum charge,
    # carried into a later Stripe invoice. ``open``/``paid``/``failed``/``void``
    # follow the Stripe invoice named by ``stripe_invoice_id``.
    stripe_invoice_id: str | None = Field(default=None, max_length=255)
    payment_status: str = Field(
        default="none", max_length=16, sa_column_kwargs={"server_default": "none"}
    )
    hosted_invoice_url: str | None = Field(default=None, sa_column=Column(Text))
    paid_at: datetime | None = Field(default=None, sa_column=Column(DateTime(timezone=True)))


class UsageAllowanceAlert(SQLModel, table=True):
    """A threshold notification already sent for one allowance in one month."""

    __tablename__ = "usage_allowance_alerts"

    tenant_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True, nullable=False
        )
    )
    metric: str = Field(primary_key=True, max_length=64)
    window_start: datetime = Field(
        sa_column=Column(DateTime(timezone=True), primary_key=True, nullable=False)
    )
    threshold: int = Field(primary_key=True)
    sent_at: datetime = Field(
        default_factory=utcnow, sa_column=Column(DateTime(timezone=True), nullable=False)
    )


class StripeEvent(SQLModel, table=True):
    """A verified Stripe webhook event, recorded once so a replay never applies twice."""

    __tablename__ = "stripe_events"

    id: str = Field(primary_key=True, max_length=255)
    tenant_id: uuid.UUID | None = Field(
        default=None,
        sa_column=Column(ForeignKey("tenants.id", ondelete="SET NULL"), index=True),
    )
    type: str = Field(max_length=128)
    outcome: str = Field(max_length=64)
    received_at: datetime = Field(
        default_factory=utcnow, sa_column=Column(DateTime(timezone=True), nullable=False)
    )


class MarketplaceSubscription(UUIDMixin, SQLModel, table=True):
    """A plan bought through a marketplace, mirrored from the marketplace.

    ``external_id`` is the marketplace's subscription id. ``tenant_id`` is set
    once the buyer configures the organization on the landing page and stays
    set while the organization exists. ``status`` is the marketplace's state:
    ``pending`` (bought, not activated), ``subscribed``, ``suspended``
    (payment failed; the organization is read-only and keeps its data) or
    ``unsubscribed``.
    """

    __tablename__ = "marketplace_subscriptions"
    __table_args__ = (
        UniqueConstraint("marketplace", "external_id", name="uq_marketplace_subscription"),
        Index(
            "uq_marketplace_subscription_tenant",
            "tenant_id",
            unique=True,
            postgresql_where=text("tenant_id IS NOT NULL"),
        ),
        CheckConstraint("marketplace IN ('microsoft')", name="ck_marketplace_subscription_market"),
        CheckConstraint(
            "status IN ('pending', 'subscribed', 'suspended', 'unsubscribed')",
            name="ck_marketplace_subscription_status",
        ),
    )

    tenant_id: uuid.UUID | None = Field(
        default=None,
        sa_column=Column(ForeignKey("tenants.id", ondelete="SET NULL"), index=True),
    )
    marketplace: str = Field(max_length=16)
    external_id: str = Field(max_length=255)
    offer_id: str = Field(max_length=255)
    plan_id: str = Field(max_length=64)
    status: str = Field(max_length=16)
    is_test: bool = Field(default=False)
    purchaser_tenant_id: str | None = Field(default=None, max_length=64)
    purchaser_object_id: str | None = Field(default=None, max_length=64)
    purchaser_email: str | None = Field(default=None, max_length=320)
    beneficiary_tenant_id: str | None = Field(default=None, max_length=64)
    beneficiary_object_id: str | None = Field(default=None, max_length=64)
    beneficiary_email: str | None = Field(default=None, max_length=320)
    activated_at: datetime | None = Field(default=None, sa_column=Column(DateTime(timezone=True)))
    created_at: datetime = Field(
        default_factory=utcnow, sa_column=Column(DateTime(timezone=True), nullable=False)
    )
    updated_at: datetime = Field(
        default_factory=utcnow, sa_column=Column(DateTime(timezone=True), nullable=False)
    )


class MarketplaceOperation(SQLModel, table=True):
    """A marketplace webhook operation, recorded once so a redelivery never applies twice.

    ``outcome`` is what Lodge did. For an operation the marketplace waits on
    (a plan change, a reinstatement) it also decides the answer Lodge reports
    back, so a redelivery after a failed report sends the same answer.
    """

    __tablename__ = "marketplace_operations"

    id: str = Field(primary_key=True, max_length=255)
    tenant_id: uuid.UUID | None = Field(
        default=None,
        sa_column=Column(ForeignKey("tenants.id", ondelete="SET NULL"), index=True),
    )
    marketplace: str = Field(max_length=16)
    subscription_external_id: str = Field(max_length=255)
    action: str = Field(max_length=32)
    outcome: str = Field(max_length=64)
    received_at: datetime = Field(
        default_factory=utcnow, sa_column=Column(DateTime(timezone=True), nullable=False)
    )
