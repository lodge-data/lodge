"""Editable materialization policy overrides for asset-graph nodes."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlmodel import Field, SQLModel

from backend.models.base import TimestampMixin, UUIDMixin


class AssetMaterializationPolicy(UUIDMixin, TimestampMixin, SQLModel, table=True):
    """One operator-editable policy row per registered asset key.

    ``freshness_sla_minutes`` is nullable so an operator can enable
    policy evaluation while inheriting the asset decorator's default
    SLA. ``enabled=False`` is an explicit opt-out that makes the
    effective policy dormant even when the decorator declares an SLA.
    """

    __tablename__ = "asset_materialization_policies"

    asset_key: str = Field(max_length=128, index=True, unique=True)
    enabled: bool = Field(default=True)
    freshness_sla_minutes: Optional[int] = Field(default=None, ge=1, le=5256000)
    downstream_policy: Optional[str] = Field(default=None, max_length=32)
    created_by: Optional[uuid.UUID] = Field(default=None, foreign_key="users.id")
    updated_by: Optional[uuid.UUID] = Field(default=None, foreign_key="users.id")


class AssetMaterializationPolicyRead(SQLModel):
    id: uuid.UUID | None = None
    asset_key: str
    enabled: bool
    default_freshness_sla_minutes: int | None
    freshness_sla_minutes: int | None
    effective_freshness_sla_minutes: int | None
    downstream_policy: str | None
    effective_downstream_policy: str
    created_at: datetime | None = None
    updated_at: datetime | None = None


class AssetMaterializationPolicyUpdate(SQLModel):
    enabled: Optional[bool] = None
    freshness_sla_minutes: Optional[int] = Field(default=None, ge=1, le=5256000)
    downstream_policy: Optional[str] = Field(default=None, max_length=32)
