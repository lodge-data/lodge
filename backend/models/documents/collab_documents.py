"""Generic realtime collaboration document state.

Rows are keyed by a polymorphic asset pointer plus a document key
(``body``, ``asset_note``, ``qda_workspace_state``, etc.). Hocuspocus
stores the binary Y.Doc state here while Lodge keeps authorization,
lineage, and version checkpoints in the normal backend model.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal, Optional

from sqlalchemy import Column, ForeignKey, LargeBinary, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, Index, SQLModel, UniqueConstraint

from backend.models.assets.kinds import AssetKind
from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin

RealtimeSessionMode = Literal["read", "write"]


class CollabDocument(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    __tablename__ = "collab_documents"
    __table_args__ = (
        UniqueConstraint(
            "project_id",
            "project_branch_id",
            "asset_kind",
            "asset_id",
            "doc_key",
            name="uq_collab_document_asset_key",
            postgresql_nulls_not_distinct=True,
        ),
        Index(
            "ix_collab_documents_asset",
            "asset_kind",
            "asset_id",
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
    )
    project_branch_id: Optional[uuid.UUID] = Field(
        default=None,
        foreign_key="project_branches.id",
        index=True,
    )
    asset_kind: str = Field(max_length=64)
    asset_id: uuid.UUID = Field(index=True)
    doc_key: str = Field(default="body", max_length=128)
    hocuspocus_name: str = Field(max_length=512, index=True)
    schema_version: int = Field(default=1)
    content_format: str = Field(default="yjs", max_length=32)
    ydoc_state: Optional[bytes] = Field(
        default=None,
        sa_column=Column(LargeBinary, nullable=True),
    )
    materialized_text: str = Field(default="", sa_column=Column(Text, nullable=False))
    materialized_json: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    last_checkpoint_version_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("asset_versions.id", ondelete="SET NULL"),
            nullable=True,
            index=True,
        ),
    )
    last_persisted_at: Optional[datetime] = Field(default=None, index=True)
    updated_by: Optional[uuid.UUID] = Field(default=None, foreign_key="users.id", index=True)


class RealtimeSessionCreate(SQLModel):
    asset_kind: AssetKind
    asset_id: uuid.UUID
    doc_key: str = Field(
        default="body",
        min_length=1,
        max_length=128,
        regex=r"^[A-Za-z0-9_.-]+$",
    )
    mode: RealtimeSessionMode = "write"


class RealtimeSessionRead(SQLModel):
    ws_url: str
    hocuspocus_name: str
    token: str
    expires_at: datetime
    collab_document_id: uuid.UUID
    mode: RealtimeSessionMode


class CollabDocumentStore(SQLModel):
    token: str
    ydoc_state_hex: Optional[str] = Field(default=None, max_length=20_000_000)
    materialized_text: Optional[str] = Field(default=None, max_length=2_000_000)
    materialized_json: Optional[dict[str, Any]] = None


class RealtimeCheckpointCreate(SQLModel):
    materialized_text: Optional[str] = Field(default=None, max_length=2_000_000)
    materialized_json: Optional[dict[str, Any]] = None
