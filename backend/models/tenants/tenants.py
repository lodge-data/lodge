"""Tenant model.

A :class:`Tenant` is an isolation boundary for an institutional
deployment of the platform. Asset tables already carry nullable
``tenant_id`` columns via :class:`TenantMixin`; this row is the
identity those columns reference once the tenant-scoped middleware
backfills FKs on existing data.

Note this model does NOT inherit from :class:`TenantMixin` — a
tenant row IS a tenant identity, not scoped by one. Pinning
this here so a future autogenerate run can't accidentally add
``tenant_id`` to ``tenants`` and create a self-referential
mess.

Status state machine:

    active <-> suspended       — admin-driven flip; either
                                 direction allowed.
    active | suspended -> deleted — terminal soft-delete.
                                    ``deleted_at`` is stamped;
                                    name + slug become reusable
                                    via the partial unique
                                    index in 0095.
    deleted -> *                — REJECTED. Recovering a
                                  deleted tenant requires a
                                  fresh tenant row, not a
                                  status flip.

The ``deleted`` row is preserved for audit + cross-reference
(historical asset rows still carry the deleted tenant_id) but
no longer accepts writes via the standard service helpers.
"""

from __future__ import annotations

import re
import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, Optional

from pydantic import field_validator
from sqlalchemy import BigInteger, CheckConstraint, Column, DateTime, Index, Numeric
from sqlalchemy import text as sa_text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import TimestampMixin, UUIDMixin

# Slug shape: lowercase alphanumeric + hyphens, must start AND
# end with alphanumeric, max 63 chars. Tighter than UUID-like
# ids — the slug appears in URLs, log lines, audit events, and
# the eventual tenant subdomain prefixes for custom-domain
# support. RFC 1123 DNS labels:
#   - max 63 octets
#   - cannot start or end with a hyphen
#   - alphanumeric + hyphen only, case-insensitive (we lowercase)
# The two-anchored-end regex (alphanumeric start, alphanumeric
# end) plus a one-char alternative for single-letter slugs
# enforces both ends. Mirrors the glossary-term slug shape so
# every public-facing identifier in the codebase agrees on the
# same RFC-1123 posture.
TENANT_SLUG_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")


_VALID_STATUSES = ("active", "suspended", "deleted")


#: ``Tenant.marketplace`` for an organization billed through Microsoft Marketplace.
MICROSOFT_MARKETPLACE = "microsoft"


class Tenant(UUIDMixin, TimestampMixin, SQLModel, table=True):
    """One tenant identity. Distinct from :class:`TenantMixin`
    which scopes per-tenant rows on every other model — this
    row IS the tenant."""

    __tablename__ = "tenants"
    __table_args__ = (
        # Partial unique indexes — only active + suspended rows
        # must be unique. The migration is the source of truth;
        # we mirror them here so SQLModel.metadata.create_all
        # (used in tests) builds an identical schema.
        Index(
            "uq_tenants_name_active",
            "name",
            unique=True,
            postgresql_where=sa_text("deleted_at IS NULL"),
        ),
        Index(
            "uq_tenants_slug_active",
            "slug",
            unique=True,
            postgresql_where=sa_text("deleted_at IS NULL"),
        ),
        Index("ix_tenants_status", "status"),
        Index(
            "ix_tenants_purge_requested",
            "purge_requested_at",
            postgresql_where=sa_text("purge_requested_at IS NOT NULL"),
        ),
        CheckConstraint(
            "status IN ('active', 'suspended', 'deleted')",
            name="ck_tenant_status",
        ),
        CheckConstraint(
            "(status = 'deleted') = (deleted_at IS NOT NULL)",
            name="ck_tenant_deleted_at_consistency",
        ),
        Index(
            "uq_tenants_stripe_customer",
            "stripe_customer_id",
            unique=True,
            postgresql_where=sa_text("stripe_customer_id IS NOT NULL"),
        ),
        Index(
            "uq_tenants_stripe_subscription",
            "stripe_subscription_id",
            unique=True,
            postgresql_where=sa_text("stripe_subscription_id IS NOT NULL"),
        ),
        CheckConstraint(
            "billing_state IN ('trialing', 'active', 'past_due', 'restricted', 'canceled')",
            name="ck_tenant_billing_state",
        ),
        CheckConstraint(
            "plan IN ('free', 'starter', 'growth', 'enterprise')", name="ck_tenant_plan"
        ),
        CheckConstraint(
            "billing_interval IS NULL OR billing_interval IN ('month', 'year')",
            name="ck_tenant_billing_interval",
        ),
        CheckConstraint("spend_cap_usd IS NULL OR spend_cap_usd >= 0", name="ck_tenant_spend_cap"),
        CheckConstraint(
            "marketplace IS NULL OR marketplace IN ('microsoft')", name="ck_tenant_marketplace"
        ),
    )

    name: str = Field(max_length=256, sa_column_kwargs={"nullable": False})
    slug: str = Field(max_length=64, sa_column_kwargs={"nullable": False})
    display_name: Optional[str] = Field(default=None, max_length=256)
    status: str = Field(default="active", max_length=16)
    settings_json: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    deleted_at: Optional[datetime] = Field(default=None)
    # When the organization's own administrator deleted it
    # (``backend.modules.tenants.self_delete``). The tenant is already
    # ``deleted``; the ``organization_purge_1m`` task removes its files and
    # rows. NULL for every other tenant, including one an operator deleted.
    purge_requested_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True))
    )
    # The purge's lease: set when a purge claims the tenant, before it deletes
    # files with the row lock released. An older claim than
    # ``organization_purge.PURGE_LEASE`` belongs to a run that died.
    purge_claimed_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True))
    )

    # Self-serve billing (``backend.modules.billing``). ``plan`` is ``free``,
    # ``starter`` or ``growth`` for a self-serve organization. Free has no
    # subscription and hard allowances. A paid plan's platform fee is the
    # Stripe subscription mirrored below, and its usage above the plan's
    # allowance Stripe charges at month close. ``enterprise`` tenants are
    # invoiced by an operator. ``restricted`` and ``canceled`` make the
    # tenant read-only.
    plan: str = Field(
        default="enterprise", max_length=16, sa_column_kwargs={"server_default": "enterprise"}
    )
    stripe_customer_id: Optional[str] = Field(default=None, max_length=255)
    stripe_subscription_id: Optional[str] = Field(default=None, max_length=255)
    billing_interval: Optional[str] = Field(default=None, max_length=8)
    trial_ends_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True))
    )
    # End of the paid (or trial) period; the next renewal while active.
    current_period_end: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True))
    )
    cancel_at_period_end: bool = Field(
        default=False, sa_column_kwargs={"server_default": sa_text("false")}
    )
    # When the subscription ended; the data is deleted 30 days later.
    canceled_at: Optional[datetime] = Field(default=None, sa_column=Column(DateTime(timezone=True)))
    card_fingerprint: Optional[str] = Field(default=None, max_length=64)
    billing_state: str = Field(
        default="active", max_length=16, sa_column_kwargs={"server_default": "active"}
    )
    billing_state_changed_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True))
    )
    # Monthly cap on the rated usage amount; None means no cap.
    spend_cap_usd: Optional[Decimal] = Field(default=None, sa_column=Column(Numeric(12, 2)))
    # This month's rated amount so far, refreshed on the balance fold.
    month_to_date_microusd: Optional[int] = Field(default=None, sa_column=Column(BigInteger))
    month_to_date_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True))
    )
    # The marketplace that bills this organization's plan, or None. A
    # ``microsoft`` organization pays Microsoft (``backend.modules.billing
    # .marketplace``), has no Stripe customer, and is held to its plan's
    # allowances with no overage.
    marketplace: Optional[str] = Field(default=None, max_length=16)

    @property
    def on_growth_trial(self) -> bool:
        """Whether this is a cardless Growth trial: hard allowances, no subscription, no bill.

        A trial Stripe ran on a subscription (signups before the Free plan)
        carries a subscription id and is billed like the plan it converts to.
        """
        return (
            self.plan == "growth"
            and self.billing_state == "trialing"
            and self.stripe_subscription_id is None
            and self.marketplace is None
        )

    @property
    def description(self) -> Optional[str]:
        """Pulled from settings_json so the admin UI can show a
        free-form blurb without a dedicated column. Most
        tenants won't have one — settings_json defaults to an
        empty dict, which gives ``None`` here."""
        value = (self.settings_json or {}).get("description")
        return value if isinstance(value, str) else None


# ---------------------------------------------------------------------------
# Pydantic schemas
# ---------------------------------------------------------------------------


def _validate_slug(value: str) -> str:
    if not isinstance(value, str):
        raise ValueError("slug must be a string")
    trimmed = value.strip().lower()
    if not TENANT_SLUG_RE.fullmatch(trimmed):
        raise ValueError(
            f"slug must match {TENANT_SLUG_RE.pattern} "
            "(lowercase alphanumeric + hyphens, max 64 chars, "
            "must start with alphanumeric)"
        )
    return trimmed


def _validate_name(value: str) -> str:
    if not isinstance(value, str):
        raise ValueError("name must be a string")
    trimmed = value.strip()
    if not trimmed:
        raise ValueError("name must not be empty")
    if len(trimmed) > 256:
        raise ValueError("name must be <= 256 chars")
    return trimmed


class TenantCreate(SQLModel):
    name: str = Field(min_length=1, max_length=256)
    slug: str = Field(max_length=64)
    display_name: Optional[str] = Field(default=None, max_length=256)
    settings: Optional[dict[str, Any]] = Field(default=None)

    @field_validator("name")
    @classmethod
    def _check_name(cls, value: str) -> str:
        return _validate_name(value)

    @field_validator("slug")
    @classmethod
    def _check_slug(cls, value: str) -> str:
        return _validate_slug(value)


class TenantUpdate(SQLModel):
    """PATCH body. All fields optional; ``slug`` and ``status``
    are intentionally NOT mutable here — slug rename would
    invalidate every URL / log / audit reference, and status
    flips go through the dedicated suspend/restore/delete
    endpoints so the state-machine guard runs in one place."""

    name: Optional[str] = Field(default=None, max_length=256)
    display_name: Optional[str] = Field(default=None, max_length=256)
    settings: Optional[dict[str, Any]] = Field(default=None)

    @field_validator("name")
    @classmethod
    def _check_name(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        return _validate_name(value)


class TenantRead(SQLModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    name: str
    slug: str
    display_name: Optional[str]
    status: str
    settings_json: dict[str, Any]
    created_at: datetime
    updated_at: datetime
    deleted_at: Optional[datetime]


__all__ = [
    "MICROSOFT_MARKETPLACE",
    "TENANT_SLUG_RE",
    "Tenant",
    "TenantCreate",
    "TenantRead",
    "TenantUpdate",
]
