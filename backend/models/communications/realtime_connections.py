"""Active realtime collaboration connection registry."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import Column, ForeignKey, Index, UniqueConstraint
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin


class RealtimeConnection(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    __tablename__ = "realtime_connections"
    __table_args__ = (
        UniqueConstraint("socket_id", name="uq_realtime_connections_socket_id"),
        Index(
            "ix_realtime_connections_active_project", "tenant_id", "project_id", "disconnected_at"
        ),
        Index("ix_realtime_connections_collab", "collab_document_id", "disconnected_at"),
    )

    socket_id: str = Field(max_length=128)
    collab_document_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("collab_documents.id", ondelete="CASCADE"), nullable=False)
    )
    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    asset_kind: str = Field(max_length=64)
    asset_id: uuid.UUID = Field(index=True)
    doc_key: str = Field(max_length=128)
    user_id: Optional[uuid.UUID] = Field(default=None, foreign_key="users.id", index=True)
    connected_at: datetime = Field(sa_column_kwargs={"nullable": False})
    last_seen_at: datetime = Field(sa_column_kwargs={"nullable": False})
    disconnected_at: Optional[datetime] = Field(default=None, index=True)
    disconnect_reason: Optional[str] = Field(default=None, max_length=128)
