"""Workspace-owned snapshot history.

Arrow-history snapshots used to live on ``Message.metadata_json`` —
one per chat, lost across conversations. This table moves them to
the workspace entity so any chat that opens the same workspace steps
through the same sequence of edits.

Polymorphic over ``workspace_kind`` (for example ``network`` or
``publication``); the target row is referenced by id
but without a foreign key (the target table depends on the kind).
Rows are append-only — the ``/workspace-snapshots`` endpoint does
not expose update or delete. ``conversation_id`` + ``message_id`` are
optional audit fields so the UI can surface "this edit came from chat
X" without creating a hard dependency on chats.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import Column, ForeignKey, Index
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, UUIDMixin, utcnow
from backend.models.communications.conversations import WorkspaceKind


class WorkspaceSnapshot(UUIDMixin, TenantMixin, SQLModel, table=True):
    __tablename__ = "workspace_snapshots"
    __table_args__ = (
        Index(
            "ix_workspace_snapshots_kind_id_created",
            "workspace_kind",
            "workspace_id",
            "created_at",
        ),
    )

    workspace_kind: str = Field(max_length=32)
    project_id: Optional[uuid.UUID] = Field(
        default=None,
        foreign_key="projects.id",
        index=True,
    )
    project_branch_id: Optional[uuid.UUID] = Field(
        default=None,
        foreign_key="project_branches.id",
        index=True,
    )
    workspace_id: uuid.UUID = Field(index=True)
    state: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False),
    )
    conversation_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("conversations.id", ondelete="CASCADE"),
            nullable=True,
            index=True,
        ),
    )
    message_id: Optional[uuid.UUID] = Field(
        default=None,
        foreign_key="messages.id",
        index=True,
    )
    created_by: Optional[uuid.UUID] = Field(
        default=None,
        foreign_key="users.id",
        index=True,
    )
    created_at: datetime = Field(
        default_factory=utcnow,
        nullable=False,
    )


class WorkspaceSnapshotCreate(SQLModel):
    workspace_kind: WorkspaceKind
    workspace_id: uuid.UUID
    state: dict[str, Any]
    conversation_id: Optional[uuid.UUID] = None
    message_id: Optional[uuid.UUID] = None


class WorkspaceSnapshotRead(SQLModel):
    id: uuid.UUID
    project_id: Optional[uuid.UUID]
    project_branch_id: Optional[uuid.UUID]
    workspace_kind: WorkspaceKind
    workspace_id: uuid.UUID
    state: dict[str, Any]
    conversation_id: Optional[uuid.UUID]
    message_id: Optional[uuid.UUID]
    created_by: Optional[uuid.UUID]
    created_at: datetime
