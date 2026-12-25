"""Durable Library copies and complete download preparation."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Column, DateTime, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel


class LibraryTransfer(SQLModel, table=True):
    __tablename__ = "library_transfers"
    id: uuid.UUID = Field(primary_key=True)
    tenant_id: uuid.UUID | None = None
    project_id: uuid.UUID
    principal_kind: str
    principal_id: str
    request: dict[str, Any] = Field(sa_column=Column(JSONB, nullable=False))
    state: str = "queued"
    cancel_requested: bool = False
    completed: int = 0
    total: int = 0
    current_label: str | None = None
    message: str | None = Field(default=None, sa_column=Column(Text))
    error: str | None = Field(default=None, sa_column=Column(Text))
    results_count: int = 0
    plan_ready: bool = False
    archive_key: str | None = None
    filename: str | None = None
    lease_token: uuid.UUID | None = None
    lease_until: datetime | None = Field(default=None, sa_column=Column(DateTime(timezone=True)))
    created_at: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))
    updated_at: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))
    started_at: datetime | None = Field(default=None, sa_column=Column(DateTime(timezone=True)))
    finished_at: datetime | None = Field(default=None, sa_column=Column(DateTime(timezone=True)))


class LibraryTransferEntry(SQLModel, table=True):
    __tablename__ = "library_transfer_entries"

    job_id: uuid.UUID = Field(
        primary_key=True, foreign_key="library_transfers.id", ondelete="CASCADE"
    )
    ordinal: int = Field(primary_key=True)
    source_type: str
    source_id: uuid.UUID
    parent_type: str | None = None
    parent_id: uuid.UUID | None = None
    name: str
    relative_path: str
    state: str = "pending"
    target: dict[str, Any] | None = Field(default=None, sa_column=Column(JSONB))
    evidence: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSONB, nullable=False))
