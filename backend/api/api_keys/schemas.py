"""Schemas for API key admin routes."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field


class ApiKeyCreate(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    user_id: Optional[uuid.UUID] = None
    service_account_id: Optional[uuid.UUID] = None
    rate_limit_per_minute: Optional[int] = Field(default=None, ge=0, le=10_000)
    # Requests the key may have in flight at once; NULL takes the tenant
    # plan's per-key ceiling.
    max_concurrent_requests: Optional[int] = Field(default=None, ge=1, le=10_000)
    expires_in_days: Optional[int] = Field(default=None, ge=1, le=3650)
    # Both default to the widest historical grant so an unchanged caller
    # issues the same key it always did: no scope matrix, every project
    # the principal can reach.
    scopes: list[str] = Field(default_factory=list)
    project_ids: Optional[list[uuid.UUID]] = None


class ApiKeyRead(BaseModel):
    id: uuid.UUID
    name: str
    user_id: Optional[uuid.UUID] = None
    service_account_id: Optional[uuid.UUID] = None
    key_prefix: str
    created_by: uuid.UUID
    created_at: datetime
    last_used_at: Optional[datetime] = None
    revoked_at: Optional[datetime] = None
    rate_limit_per_minute: Optional[int] = None
    max_concurrent_requests: Optional[int] = None
    expires_at: Optional[datetime] = None
    is_expired: bool = False
    scopes: list[str] = []
    project_ids: Optional[list[uuid.UUID]] = None


class ApiKeyIssued(ApiKeyRead):
    plaintext: str


class ScopeUpdateBody(BaseModel):
    scopes: list[str]


class ScopeCatalogEntry(BaseModel):
    name: str
    description: str


class RevokeIdleRequest(BaseModel):
    idle_days: int = Field(ge=7, le=365)


class RevokeIdleResponse(BaseModel):
    revoked_count: int
    revoked_ids: list[uuid.UUID]


class RotateBody(BaseModel):
    grace_hours: int = Field(default=24, ge=1, le=720)


class RotateResponse(BaseModel):
    rotated_id: uuid.UUID
    successor: ApiKeyIssued
    grace_until: datetime


class FinalizeResponse(BaseModel):
    finalized_count: int
    finalized_ids: list[uuid.UUID]


__all__ = [
    "ApiKeyCreate",
    "ApiKeyIssued",
    "ApiKeyRead",
    "FinalizeResponse",
    "RevokeIdleRequest",
    "RevokeIdleResponse",
    "RotateBody",
    "RotateResponse",
    "ScopeCatalogEntry",
    "ScopeUpdateBody",
]
