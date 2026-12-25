"""Durable pg_dump snapshot backup run tracking."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

import sqlalchemy as sa
from sqlmodel import Field, SQLModel

from backend.models.base import UUIDMixin, utcnow

STATUS_RUNNING = "running"
STATUS_SUCCESS = "success"
STATUS_FAILURE = "failure"

SOURCE_MANUAL = "manual"
SOURCE_SCHEDULED = "scheduled"


class BackupRun(UUIDMixin, SQLModel, table=True):
    __tablename__ = "backup_runs"

    started_at: datetime = Field(
        default_factory=utcnow,
        sa_column_kwargs={"nullable": False},
    )
    finished_at: Optional[datetime] = Field(default=None)
    status: str = Field(max_length=16, sa_column_kwargs={"nullable": False})
    filename: Optional[str] = Field(default=None, max_length=255)
    size_bytes: Optional[int] = Field(
        default=None,
        sa_column=sa.Column(sa.BigInteger(), nullable=True),
    )
    error_text: Optional[str] = Field(default=None)
    actor_user_id: Optional[uuid.UUID] = Field(default=None, foreign_key="users.id")
    source: str = Field(
        default=SOURCE_MANUAL,
        max_length=16,
        sa_column_kwargs={"nullable": False},
    )


class BackupRunRead(SQLModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    started_at: datetime
    finished_at: Optional[datetime]
    status: str
    filename: Optional[str]
    size_bytes: Optional[int]
    error_text: Optional[str]
    source: str


__all__ = [
    "BackupRun",
    "BackupRunRead",
    "SOURCE_MANUAL",
    "SOURCE_SCHEDULED",
    "STATUS_FAILURE",
    "STATUS_RUNNING",
    "STATUS_SUCCESS",
]
