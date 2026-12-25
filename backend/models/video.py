"""Governed video assets and their time-addressed workspaces."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, model_validator
from pydantic import Field as PydanticField
from sqlalchemy import BigInteger, Column, Float, ForeignKey, Integer, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import ArchiveMixin, TenantMixin, TimestampMixin, UUIDMixin


class VideoAsset(UUIDMixin, TimestampMixin, TenantMixin, ArchiveMixin, SQLModel, table=True):
    """Semantic video derived from one immutable stored file."""

    __tablename__ = "videos"
    __table_args__ = (
        UniqueConstraint(
            "project_branch_id",
            "source_file_id",
            name="uq_videos_branch_source_file",
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    )
    project_branch_id: Optional[uuid.UUID] = Field(
        default=None, foreign_key="project_branches.id", index=True
    )
    name: str = Field(max_length=512, index=True)
    source_file_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("files.id", ondelete="RESTRICT"), index=True)
    )
    content_type: str = Field(max_length=256)
    size_bytes: int = Field(default=0, ge=0, sa_type=BigInteger)
    duration_seconds: Optional[float] = Field(default=None, sa_column=Column(Float, nullable=True))
    width: Optional[int] = Field(default=None, sa_column=Column(Integer, nullable=True))
    height: Optional[int] = Field(default=None, sa_column=Column(Integer, nullable=True))
    technical_metadata: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    created_by: Optional[uuid.UUID] = Field(default=None, foreign_key="users.id", index=True)


class VideoAnnotation(BaseModel):
    """A complete time range and its human-readable observation."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID = PydanticField(default_factory=uuid.uuid4)
    start_seconds: float = PydanticField(ge=0)
    end_seconds: Optional[float] = PydanticField(default=None, ge=0)
    label: str = PydanticField(min_length=1, max_length=240)
    note: str = PydanticField(default="", max_length=100_000)
    entity_id: Optional[uuid.UUID] = None
    #: Who owns the marker when it was not placed by hand, e.g.
    #: ``pipeline:<definition id>:<node key>``. A pipeline step replaces only the
    #: markers carrying its own source, so markers people added are kept.
    source: Optional[str] = PydanticField(default=None, min_length=1, max_length=240)
    #: The pipeline step that first placed the marker. Unlike ``source`` it
    #: stays after a person edits the marker, so their edit can be written back
    #: as a correction to the step's linked record. Only the server sets it.
    placed_by: Optional[str] = PydanticField(default=None, min_length=1, max_length=240)

    @model_validator(mode="after")
    def validate_range(self) -> "VideoAnnotation":
        if self.end_seconds is not None and self.end_seconds < self.start_seconds:
            raise ValueError("end_seconds must be greater than or equal to start_seconds")
        return self


class VideoWorkspace(UUIDMixin, TimestampMixin, TenantMixin, ArchiveMixin, SQLModel, table=True):
    """Mutable transcript and time-addressed observations for a video."""

    __tablename__ = "video_workspaces"
    __table_args__ = (
        UniqueConstraint(
            "project_branch_id",
            "video_id",
            name="uq_video_workspaces_branch_video",
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    )
    project_branch_id: Optional[uuid.UUID] = Field(
        default=None, foreign_key="project_branches.id", index=True
    )
    video_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("videos.id", ondelete="CASCADE"), index=True)
    )
    name: str = Field(max_length=512, index=True)
    description: Optional[str] = Field(default=None, sa_column=Column(Text))
    transcript_text: str = Field(default="", sa_column=Column(Text, nullable=False))
    annotations_json: list[dict[str, Any]] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default="[]"),
    )
    settings_json: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    created_by: Optional[uuid.UUID] = Field(default=None, foreign_key="users.id", index=True)


class VideoAssetRead(SQLModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    project_id: uuid.UUID
    name: str
    source_file_id: uuid.UUID
    content_type: str
    size_bytes: int
    duration_seconds: Optional[float]
    width: Optional[int]
    height: Optional[int]
    technical_metadata: dict[str, Any]
    created_at: datetime
    updated_at: datetime
    archived_at: Optional[datetime]


class VideoAssetTechnicalUpdate(SQLModel):
    duration_seconds: Optional[float] = Field(default=None, ge=0, le=604_800)
    width: Optional[int] = Field(default=None, ge=1, le=32_768)
    height: Optional[int] = Field(default=None, ge=1, le=32_768)


class VideoWorkspaceRead(SQLModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    project_id: uuid.UUID
    video_id: uuid.UUID
    name: str
    description: Optional[str]
    transcript_text: str
    annotations: list[VideoAnnotation]
    settings_json: dict[str, Any]
    source_file_id: uuid.UUID
    content_type: str
    size_bytes: int
    duration_seconds: Optional[float]
    width: Optional[int]
    height: Optional[int]
    created_at: datetime
    updated_at: datetime
    archived_at: Optional[datetime]


class VideoWorkspaceSummaryRead(SQLModel):
    id: uuid.UUID
    project_id: uuid.UUID
    video_id: uuid.UUID
    name: str
    description: Optional[str]
    annotation_count: int
    has_transcript: bool
    created_at: datetime
    updated_at: datetime
    archived_at: Optional[datetime]


class VideoWorkspaceUpdate(SQLModel):
    expected_updated_at: Optional[datetime] = None
    name: Optional[str] = Field(default=None, min_length=1, max_length=512)
    description: Optional[str] = Field(default=None, max_length=4096)
    transcript_text: Optional[str] = Field(default=None, max_length=5_000_000)
    annotations: Optional[list[VideoAnnotation]] = PydanticField(default=None, max_length=10_000)
