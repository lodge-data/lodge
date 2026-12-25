"""Durable provider receipts prevent repeated accounting writes across runs."""

import uuid
from typing import Any

from sqlalchemy import Column, ForeignKey, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, TimestampMixin


class ConnectorWritebackReceipt(TenantMixin, TimestampMixin, SQLModel, table=True):
    __tablename__ = "connector_writeback_receipts"

    id: uuid.UUID = Field(primary_key=True)
    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    connector_id: uuid.UUID | None = Field(
        default=None,
        sa_column=Column(ForeignKey("connector_configs.id", ondelete="SET NULL"), index=True),
    )
    request_key: str = Field(sa_column=Column(Text, nullable=False))
    request_hash: str = Field(max_length=64)
    request: dict[str, Any] = Field(sa_column=Column(JSONB, nullable=False))
    response: dict[str, Any] | None = Field(default=None, sa_column=Column(JSONB))
    last_failure: dict[str, Any] | None = Field(default=None, sa_column=Column(JSONB))
