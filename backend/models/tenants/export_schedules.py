"""Per-tenant encrypted export schedule (L07)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlmodel import Field, SQLModel

from backend.models.base import TimestampMixin, UUIDMixin


class TenantExportSchedule(UUIDMixin, TimestampMixin, SQLModel, table=True):
    __tablename__ = "tenant_export_schedules"

    tenant_id: uuid.UUID = Field(
        foreign_key="tenants.id",
        sa_column_kwargs={"nullable": False},
    )
    enabled: bool = Field(default=True)
    cron: str = Field(max_length=64, sa_column_kwargs={"nullable": False})
    retention_days: int = Field(ge=1, le=3650)
    last_run_at: Optional[datetime] = Field(default=None)
    updated_by: Optional[uuid.UUID] = Field(
        default=None,
        foreign_key="users.id",
    )


class TenantExportScheduleRead(SQLModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    tenant_id: uuid.UUID
    enabled: bool
    cron: str
    retention_days: int
    last_run_at: Optional[datetime]
    created_at: Optional[datetime]
    updated_at: Optional[datetime]
    updated_by: Optional[uuid.UUID]


class TenantExportScheduleUpdate(SQLModel):
    """Request body for the per-tenant schedule PUT endpoint."""

    enabled: bool = True
    cron: str = Field(min_length=1, max_length=64)
    retention_days: int = Field(ge=1, le=3650)


__all__ = [
    "TenantExportSchedule",
    "TenantExportScheduleRead",
    "TenantExportScheduleUpdate",
]
