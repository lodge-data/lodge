"""Schemas for document workspace routes."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel


class DocumentWorkspaceSummaryRead(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    name: str
    description: str | None
    source_document_id: uuid.UUID | None
    content_format: str
    materialized_text_preview: str
    materialized_text_length: int
    created_at: datetime
    updated_at: datetime
    archived_at: datetime | None

