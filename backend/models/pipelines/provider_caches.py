"""Durable provider-result cache for managed transforms.

Rows may be tenant-scoped or deployment-scoped and are keyed by provider,
operation kind, normalized query hash, and a provider-contract config hash.
The cache stores normalized provider payloads rather than raw query text so
repeated pipeline runs can avoid replaying external lookups without exposing
contact or address search strings in an operator-facing table.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, Column, DateTime, Index
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel, UniqueConstraint

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin


class ManagedProviderCache(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """One normalized cached response for a managed-transform provider lookup."""

    __tablename__ = "managed_provider_cache"
    __table_args__ = (
        CheckConstraint(
            "status IN ('ok','not_found')",
            name="ck_managed_provider_cache_status",
        ),
        UniqueConstraint(
            "tenant_id",
            "provider",
            "operation_kind",
            "query_hash",
            "config_hash",
            name="uq_managed_provider_cache_key",
            postgresql_nulls_not_distinct=True,
        ),
        Index(
            "ix_managed_provider_cache_lookup",
            "tenant_id",
            "provider",
            "operation_kind",
            "query_hash",
            "config_hash",
        ),
        Index("ix_managed_provider_cache_expires_at", "expires_at"),
    )

    provider: str = Field(max_length=64)
    operation_kind: str = Field(max_length=64)
    query_hash: str = Field(max_length=64)
    config_hash: str = Field(max_length=64)
    status: str = Field(max_length=32)
    payload: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False),
    )
    expires_at: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))
