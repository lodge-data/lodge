"""WAL-G base-backup tracking model (L02).

One row per base-backup attempt. ``status`` transitions from
``running`` to ``success`` or ``failure``; the row is durable for
audit even when WAL-G itself failed before producing a backup name.

The corresponding migration is ``0151_walg_base_backups.py``. The
runner that fills this table lives in
``backend/core/ops/wal_g.py``.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlmodel import Field, SQLModel

from backend.models.base import UUIDMixin, utcnow

STATUS_RUNNING = "running"
STATUS_SUCCESS = "success"
STATUS_FAILURE = "failure"

SOURCE_MANUAL = "manual"
SOURCE_SCHEDULED = "scheduled"


class WalgBaseBackup(UUIDMixin, SQLModel, table=True):
    __tablename__ = "walg_base_backups"

    started_at: datetime = Field(
        default_factory=utcnow,
        sa_column_kwargs={"nullable": False},
    )
    finished_at: Optional[datetime] = Field(default=None)
    # 'running' | 'success' | 'failure' — DB CHECK constraint enforces.
    status: str = Field(max_length=16, sa_column_kwargs={"nullable": False})
    backup_name: Optional[str] = Field(default=None, max_length=255)
    size_bytes: Optional[int] = Field(default=None)
    error_text: Optional[str] = Field(default=None)
    actor_user_id: Optional[uuid.UUID] = Field(
        default=None,
        foreign_key="users.id",
    )
    # 'manual' (admin-triggered) | 'scheduled' (runner via cron).
    source: str = Field(
        default=SOURCE_MANUAL,
        max_length=16,
        sa_column_kwargs={"nullable": False},
    )


class WalgBaseBackupRead(SQLModel):
    """Read shape for the admin endpoint. Truncates ``error_text`` to
    keep the JSON small; full text lives in the DB row."""

    model_config = {"from_attributes": True}

    id: uuid.UUID
    started_at: datetime
    finished_at: Optional[datetime]
    status: str
    backup_name: Optional[str]
    size_bytes: Optional[int]
    error_text: Optional[str]
    source: str


__all__ = [
    "SOURCE_MANUAL",
    "SOURCE_SCHEDULED",
    "STATUS_FAILURE",
    "STATUS_RUNNING",
    "STATUS_SUCCESS",
    "WalgBaseBackup",
    "WalgBaseBackupRead",
]
