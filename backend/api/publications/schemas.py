"""Publication API response schemas."""

from __future__ import annotations

import uuid
from typing import Optional

from pydantic import BaseModel

from backend.models.publishing import PinnedVersionInfo


class NotebookPublicationPreview(BaseModel):
    publication_id: uuid.UUID
    label: str
    title: str
    description: Optional[str] = None
    published_at: Optional[str] = None
    format: str
    html: str
    pinned_version: Optional[PinnedVersionInfo] = None
