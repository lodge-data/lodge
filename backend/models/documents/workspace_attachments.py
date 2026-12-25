"""Attachments embedded in editable document workspaces."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import BigInteger, Column, ForeignKey
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin


class DocumentWorkspaceAttachment(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    SQLModel,
    table=True,
):
    __tablename__ = "document_workspace_attachments"

    workspace_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("document_workspaces.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
    )
    project_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
    )
    project_branch_id: uuid.UUID | None = Field(
        default=None,
        sa_column=Column(
            ForeignKey("project_branches.id", ondelete="CASCADE"),
            nullable=True,
            index=True,
        ),
    )
    blob_key: str = Field(max_length=1024, index=True)
    filename: str = Field(max_length=512)
    content_type: str = Field(max_length=255)
    size_bytes: int = Field(sa_column=Column(BigInteger, nullable=False))
    uploaded_by: uuid.UUID | None = Field(default=None, foreign_key="users.id", index=True)


class DocumentWorkspaceAttachmentRead(SQLModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    workspace_id: uuid.UUID
    project_id: uuid.UUID
    filename: str
    content_type: str
    size_bytes: int
    uploaded_by: uuid.UUID | None
    created_at: datetime
    updated_at: datetime
    url: str
