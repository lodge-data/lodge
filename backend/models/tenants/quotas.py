"""Per-tenant per-metric quota limits.

Operator-configured caps for the metering stream that the usage
metering pipeline feeds. Quotas are read by service helpers that compute
current usage from ``usage_events`` and compare against
``limit_value``.

Period semantics:
- ``monthly`` — calendar month UTC, resets at the 1st (matches
  the existing LLM cost cap behavior in
  ``backend/core/ops/token_usage.py``)
- ``daily`` — calendar day UTC, resets at midnight
- ``hourly`` — calendar hour, resets at :00
- ``total`` — lifetime sum, never resets

NOT-NULL ``tenant_id``: quotas require a real tenant. The
instance-default (``tenant_id=NULL``) has no billing scope to
enforce against. ON DELETE CASCADE so a tenant purge sweeps
its quotas; orphaned rows have no operational meaning.
"""

from __future__ import annotations

import uuid
from typing import Optional

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Column,
    ForeignKey,
    Index,
    UniqueConstraint,
)
from sqlmodel import Field, SQLModel

from backend.models.base import TimestampMixin, UUIDMixin
from backend.models.usage.events import USAGE_METRIC_NAMES


def _build_metric_check_clause() -> str:
    quoted = ",".join(f"'{name}'" for name in USAGE_METRIC_NAMES)
    return f"metric IN ({quoted})"


# Canonical period values. Mirror the CHECK constraint string;
# tests pin both representations together.
QUOTA_PERIOD_MONTHLY = "monthly"
QUOTA_PERIOD_DAILY = "daily"
QUOTA_PERIOD_HOURLY = "hourly"
QUOTA_PERIOD_TOTAL = "total"

QUOTA_PERIODS: tuple[str, ...] = (
    QUOTA_PERIOD_MONTHLY,
    QUOTA_PERIOD_DAILY,
    QUOTA_PERIOD_HOURLY,
    QUOTA_PERIOD_TOTAL,
)


class TenantQuota(UUIDMixin, TimestampMixin, SQLModel, table=True):
    """One operator-configured quota for a (tenant, metric, period)."""

    __tablename__ = "tenant_quotas"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "metric",
            "period",
            name="uq_tenant_quotas_scope",
        ),
        CheckConstraint(
            _build_metric_check_clause(),
            name="ck_tenant_quotas_metric",
        ),
        CheckConstraint(
            "limit_value > 0",
            name="ck_tenant_quotas_limit_positive",
        ),
        CheckConstraint(
            "period IN ('monthly','daily','hourly','total')",
            name="ck_tenant_quotas_period",
        ),
        Index(
            "ix_tenant_quotas_tenant_metric",
            "tenant_id",
            "metric",
        ),
    )

    tenant_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
    )
    metric: str = Field(max_length=64)
    limit_value: int = Field(sa_column=Column(BigInteger, nullable=False))
    period: str = Field(max_length=32)
    enabled: bool = Field(default=True)
    created_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )


__all__ = [
    "QUOTA_PERIOD_DAILY",
    "QUOTA_PERIOD_HOURLY",
    "QUOTA_PERIOD_MONTHLY",
    "QUOTA_PERIOD_TOTAL",
    "QUOTA_PERIODS",
    "TenantQuota",
]
