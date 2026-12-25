from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import BigInteger, Column, ForeignKey
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel, Text

from backend.models.base import (
    ArchiveMixin,
    SoftDeleteMixin,
    TenantMixin,
    TimestampMixin,
    UUIDMixin,
)

#: ``FileAsset.extra_metadata["source"]`` of a file a pipeline's function step wrote.
FUNCTION_OUTPUT_FILE_SOURCE = "function_file_output"


class FileAssetBase(SQLModel):
    name: str = Field(max_length=1024)
    filename: str = Field(max_length=512)
    content_type: str = Field(max_length=256, default="application/octet-stream")
    size_bytes: int = Field(default=0, ge=0, sa_type=BigInteger)
    project_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=True,
            index=True,
        ),
    )


class FileAsset(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    SoftDeleteMixin,
    ArchiveMixin,
    FileAssetBase,
    table=True,
):
    """Generic file/blob asset with original bytes in object storage."""

    __tablename__ = "files"

    blob_key: str = Field(max_length=1024)
    content_hash: Optional[str] = Field(default=None, max_length=128)
    preview_text: Optional[str] = Field(default=None, sa_column=Column(Text))
    extra_metadata: Optional[dict[str, Any]] = Field(
        default=None,
        sa_column=Column("metadata", JSONB),
    )
    project_branch_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("project_branches.id", ondelete="CASCADE"),
            nullable=True,
            index=True,
        ),
    )
    created_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True),
    )


class FileAssetCreate(SQLModel):
    name: str
    filename: str
    content_type: str = "application/octet-stream"
    size_bytes: int = 0
    project_id: Optional[uuid.UUID] = None
    extra_metadata: Optional[dict[str, Any]] = None


class FileAssetRead(SQLModel):
    id: uuid.UUID
    name: str
    filename: str
    content_type: str
    size_bytes: int
    content_hash: Optional[str] = None
    project_id: Optional[uuid.UUID]
    extra_metadata: Optional[dict[str, Any]] = None
    project_branch_id: Optional[uuid.UUID] = None
    has_blob: bool = False
    archived_at: Optional[datetime] = None
    deleted_at: Optional[datetime] = None
