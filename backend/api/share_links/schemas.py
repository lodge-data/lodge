"""Pydantic schemas for share-link routes."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field


class ShareLinkIssueRequest(BaseModel):
    asset_kind: str = Field(min_length=1, max_length=64)
    asset_id: uuid.UUID
    password: Optional[str] = Field(default=None, min_length=1, max_length=256)
    expires_at: Optional[datetime] = None
    max_views: Optional[int] = Field(default=None, ge=1, le=1_000_000)


class ShareLinkIssueResponse(BaseModel):
    id: uuid.UUID
    plaintext: str
    asset_kind: str
    asset_id: uuid.UUID
    has_password: bool
    expires_at: Optional[datetime]
    max_views: Optional[int]
    created_at: datetime


class ShareLinkListEntry(BaseModel):
    id: uuid.UUID
    asset_kind: str
    asset_id: uuid.UUID
    has_password: bool
    expires_at: Optional[datetime]
    max_views: Optional[int]
    view_count: int
    revoked_at: Optional[datetime]
    created_at: datetime
    created_by: Optional[uuid.UUID]


class ShareLinkRedeemResponse(BaseModel):
    asset_kind: str
    asset_id: uuid.UUID
    label: str
    description: Optional[str]
    expires_at: Optional[datetime]
    source_name_at_publish: Optional[str] = None
    source_type: Optional[str] = None
    citation_metadata: Optional[dict] = None
    parent_publication_id: Optional[uuid.UUID] = None
    pinned_version: Optional[dict] = None
    created_at: Optional[datetime] = None
    branding: Optional[dict] = None


__all__ = [
    "ShareLinkIssueRequest",
    "ShareLinkIssueResponse",
    "ShareLinkListEntry",
    "ShareLinkRedeemResponse",
]
