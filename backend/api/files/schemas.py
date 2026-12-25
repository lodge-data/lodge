"""Schemas for project file asset routes."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from pydantic import BaseModel, RootModel
from sqlmodel import Field, SQLModel


class FilePromotedAssetRead(SQLModel):
    """One asset produced or reused by a file promotion."""

    kind: str
    id: uuid.UUID
    name: str
    sheet_name: Optional[str] = None
    row_count: Optional[int] = None
    chunk_count: Optional[int] = None
    ingest_status: Optional[str] = None


class FilePromotionResult(SQLModel):
    """Response for promoting a File into semantic assets."""

    target_kind: str
    status: str
    assets: list[FilePromotedAssetRead]
    job_id: uuid.UUID | None = None
    # Set for a document when the organization has no search model connected:
    # the document is kept and waits to be indexed, and this says why.
    indexing_blocked: str | None = None


class UploadSessionCreate(SQLModel):
    """What a client declares before sending the first chunk.

    The string bounds match the session table's columns. A table model
    does not validate its own field lengths, so without them an
    over-long name reaches PostgreSQL and comes back as a 500 rather
    than a refusal the caller can read. The stored name is sanitized
    again at the sink, where the file asset is created.
    """

    filename: str = Field(min_length=1, max_length=512)
    content_type: str = Field(default="application/octet-stream", max_length=256)
    size_bytes: int


class UploadLimits(BaseModel):
    """The sizes and lifetime a client plans an upload with."""

    max_file_bytes: int
    chunk_bytes: int
    direct_upload_bytes: int
    session_ttl_seconds: int


class UploadChecksums(RootModel[list[str]]):
    """SHA-256 hex digests of the stored parts from ``offset``, in order."""


class UploadSessionRead(SQLModel):
    """An upload's durable progress cursor.

    ``next_chunk_index`` and ``received_bytes`` are what a client resumes
    from: after any ambiguous failure it re-reads this and continues,
    rather than guessing whether the server kept the last chunk.
    """

    id: uuid.UUID
    status: str
    filename: str
    content_type: str
    size_bytes: int
    chunk_bytes: int
    received_bytes: int
    next_chunk_index: int
    file_id: Optional[uuid.UUID] = None
    phase: str | None = None
    processed_bytes: int = 0
    error_message: str | None = None
    expires_at: datetime | None = None
    created_at: datetime | None = None
    completed_file: dict | None = None
