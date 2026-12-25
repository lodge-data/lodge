"""Durable, cancellable restores of historical DataTable transactions."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import Column, ForeignKey, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import ProjectBranchMixin, TenantMixin, TimestampMixin, UUIDMixin

ACTIVE_RESTORE_STATUSES = frozenset({"queued", "running", "cancelling"})
TERMINAL_RESTORE_STATUSES = frozenset({"succeeded", "failed", "cancelled"})


class DataTableRestoreRun(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    ProjectBranchMixin,
    SQLModel,
    table=True,
):
    __tablename__ = "data_table_restore_runs"

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    datatable_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("data_tables.id", ondelete="CASCADE"), nullable=False, index=True
        )
    )
    source_transaction_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("data_table_transactions.id", ondelete="RESTRICT"),
            nullable=False,
        )
    )
    restored_transaction_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("data_table_transactions.id", ondelete="SET NULL"), nullable=True
        ),
    )
    requested_by: uuid.UUID = Field(
        sa_column=Column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    )
    status: str = Field(default="queued", max_length=32, index=True)
    progress: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    error_text: Optional[str] = Field(default=None, sa_column=Column(Text))
    cancel_requested: bool = Field(default=False, index=True)
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None


class DataTableRestoreRunRead(SQLModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    project_id: uuid.UUID
    datatable_id: uuid.UUID
    source_transaction_id: uuid.UUID
    restored_transaction_id: Optional[uuid.UUID]
    status: str
    progress: dict[str, Any]
    error_text: Optional[str]
    cancel_requested: bool
    started_at: Optional[datetime]
    completed_at: Optional[datetime]
    created_at: datetime
    updated_at: datetime


__all__ = [
    "ACTIVE_RESTORE_STATUSES",
    "TERMINAL_RESTORE_STATUSES",
    "DataTableRestoreRun",
    "DataTableRestoreRunRead",
]
