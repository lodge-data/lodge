"""How far a live consumer has read a DataTable's transaction history."""

from __future__ import annotations

import uuid
from typing import Optional

from sqlalchemy import Column, ForeignKey, Index, String
from sqlalchemy.dialects.postgresql import UUID
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin

CONSUMER_OBSERVATION_MAPPING = "observation_mapping"
CONSUMER_INCREMENTAL_TRANSFORM = "incremental_transform"
CONSUMER_KINDS = (CONSUMER_OBSERVATION_MAPPING, CONSUMER_INCREMENTAL_TRANSFORM)


class DataTableReadCursor(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """The last table transaction a consumer has fully processed.

    A live pipeline step reads only the rows committed after this transaction,
    then advances it in the same database transaction as its own writes, so a
    window that fails is read again and a window that succeeded is never read
    twice. ``consumer_id`` is the mapping or transform doing the reading.
    """

    __tablename__ = "datatable_read_cursors"
    __table_args__ = (
        Index(
            "uq_datatable_read_cursor_consumer",
            "consumer_kind",
            "consumer_id",
            "datatable_id",
            unique=True,
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    consumer_kind: str = Field(sa_column=Column(String(32), nullable=False))
    consumer_id: uuid.UUID = Field(sa_column=Column(UUID(as_uuid=True), nullable=False))
    datatable_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("data_tables.id", ondelete="CASCADE"), nullable=False, index=True
        )
    )
    transaction_id: Optional[uuid.UUID] = Field(
        default=None, sa_column=Column(UUID(as_uuid=True), nullable=True)
    )


__all__ = [
    "CONSUMER_INCREMENTAL_TRANSFORM",
    "CONSUMER_KINDS",
    "CONSUMER_OBSERVATION_MAPPING",
    "DataTableReadCursor",
]
