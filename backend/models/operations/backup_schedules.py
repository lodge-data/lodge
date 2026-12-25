"""Runtime-configurable backup schedule.

One row per scope in ``backup_schedule_config`` overrides the
deployment-level ``settings.scheduled_backup_*`` defaults. Operators
set it via ``PUT /api/admin/backup/schedule`` without restarting the
container.

Scopes:
  - ``tenant_id = NULL``: global default, keyed on SCHEDULE_ROW_ID
    sentinel UUID for backward-compat upsert semantics.
  - ``tenant_id = <uuid>``: per-tenant override. Each tenant with a
    row uses its own cron + retention; falls back to the global row
    (or settings defaults) when no tenant row exists.

The API enforces at-most-one row per scope via the
``uq_backup_schedule_tenant`` NULLS NOT DISTINCT constraint.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlmodel import Field, SQLModel

from backend.models.base import TimestampMixin, UUIDMixin

# Sentinel primary key for the global (NULL-tenant) row. Keeps the
# upsert a known-key ON CONFLICT DO UPDATE rather than needing a
# WHERE tenant_id IS NULL upsert (which PostgreSQL doesn't support
# via a standard ON CONFLICT clause on a nullable column without the
# NULLS NOT DISTINCT constraint).
SCHEDULE_ROW_ID = uuid.UUID("00000000-0000-0000-0000-000000000001")


class BackupScheduleConfig(UUIDMixin, TimestampMixin, SQLModel, table=True):
    """One config row per backup scope (global or per-tenant)."""

    __tablename__ = "backup_schedule_config"

    tenant_id: Optional[uuid.UUID] = Field(
        default=None,
        description="NULL = global default row. Non-NULL = per-tenant override. "
        "Plain UUID (no FK) so backup schedules can be provisioned before "
        "the tenant row exists and aren't cascade-deleted with the tenant.",
    )
    enabled: bool = Field(default=True)
    cron: str = Field(max_length=64, default="0 3 * * *")
    retention_count: int = Field(
        default=7,
        ge=1,
        le=1000,
        description="Number of most-recent backup files to keep. "
        "Older files are deleted after each successful scheduled run.",
    )
    updated_by: Optional[uuid.UUID] = Field(
        default=None,
        foreign_key="users.id",
        description="Admin user who last changed the schedule. "
        "NULL means the row has never been written via the API.",
    )


class BackupScheduleRead(SQLModel):
    """Response body for GET /admin/backup/schedule."""

    enabled: bool
    cron: str
    retention_count: int
    updated_at: Optional[datetime]
    updated_by: Optional[uuid.UUID]
    tenant_id: Optional[uuid.UUID] = None


class BackupScheduleUpdate(SQLModel):
    """Request body for PUT /admin/backup/schedule."""

    enabled: bool = True
    cron: str = Field(min_length=1, max_length=64)
    retention_count: int = Field(ge=1, le=1000)
