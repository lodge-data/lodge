"""Durable reservations for work admitted against resource allowances."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, Boolean, CheckConstraint, Column, DateTime, Index, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import UUIDMixin, utcnow


class UsageBalance(SQLModel, table=True):
    """Current quota windows of settled, folded usage (see ``metering.balances``).

    Raw admissions retain the complete history. The table's legacy ``pending``
    and ``active`` columns are no longer read or written; open admissions are
    counted from ``usage_admissions``.
    """

    __tablename__ = "usage_balances"
    scope: str = Field(primary_key=True, max_length=48)
    metric: str = Field(primary_key=True, max_length=64)
    payer: str = Field(primary_key=True, max_length=16)
    windows: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSONB, nullable=False))


class UsageAdmission(UUIDMixin, SQLModel, table=True):
    __tablename__ = "usage_admissions"
    __table_args__ = (
        Index("uq_usage_admission_operation", "operation_id", "metric", unique=True),
        Index("ix_usage_admission_scope", "tenant_id", "metric", "started_at"),
        Index(
            "ix_usage_admission_unsettled",
            "started_at",
            postgresql_where=text("actual IS NULL"),
        ),
        # Exactly the rows a balance read adds on top of usage_balances.windows.
        Index(
            "ix_usage_admission_open",
            "tenant_id",
            "metric",
            postgresql_where=text("actual IS NULL OR NOT in_balance"),
        ),
        CheckConstraint(
            "reserved >= 0 AND (actual IS NULL OR actual >= 0)", name="ck_usage_admission_quantity"
        ),
        CheckConstraint(
            "status IN ('reserved','completed','failed','uncertain')",
            name="ck_usage_admission_status",
        ),
    )

    # Explicit scope: accounting must not inherit a different ambient tenant.
    tenant_id: uuid.UUID | None = Field(default=None, index=True)
    operation_id: uuid.UUID = Field(index=True)
    metric: str = Field(max_length=64)
    reserved: int = Field(sa_column=Column(BigInteger, nullable=False))
    actual: int | None = Field(default=None, sa_column=Column(BigInteger))
    status: str = Field(default="reserved", max_length=16)
    payer: str = Field(default="lodge", max_length=16)
    started_at: datetime = Field(
        default_factory=utcnow, sa_column=Column(DateTime(timezone=True), nullable=False)
    )
    settled_at: datetime | None = Field(default=None, sa_column=Column(DateTime(timezone=True)))
    details: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSONB, nullable=False))
    # False from settlement until ``fold_settled_usage`` adds ``actual`` to the
    # scope's balance windows. Rows written already counted default to true.
    in_balance: bool = Field(
        default=True,
        sa_column=Column(Boolean, nullable=False, server_default=text("true")),
    )
