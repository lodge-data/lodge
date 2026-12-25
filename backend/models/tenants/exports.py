"""Tenant export run history (L07).

One row per export attempt — manual or scheduled. Persists the
storage key, encryption-key fingerprint, size, and outcome so the
admin UI can list past exports + offer download links.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlmodel import Field, SQLModel

from backend.models.base import UUIDMixin, utcnow

STATUS_RUNNING = "running"
STATUS_SUCCESS = "success"
STATUS_FAILURE = "failure"

SOURCE_MANUAL = "manual"
SOURCE_SCHEDULED = "scheduled"


class TenantExport(UUIDMixin, SQLModel, table=True):
    __tablename__ = "tenant_exports"

    tenant_id: uuid.UUID = Field(
        foreign_key="tenants.id",
        sa_column_kwargs={"nullable": False},
    )
    started_at: datetime = Field(
        default_factory=utcnow,
        sa_column_kwargs={"nullable": False},
    )
    finished_at: Optional[datetime] = Field(default=None)
    status: str = Field(max_length=16, sa_column_kwargs={"nullable": False})
    storage_key: Optional[str] = Field(default=None, max_length=512)
    size_bytes: Optional[int] = Field(default=None)
    encryption_key_fingerprint: Optional[str] = Field(default=None, max_length=32)
    error_text: Optional[str] = Field(default=None)
    actor_user_id: Optional[uuid.UUID] = Field(
        default=None,
        foreign_key="users.id",
    )
    source: str = Field(
        default=SOURCE_MANUAL,
        max_length=16,
        sa_column_kwargs={"nullable": False},
    )


class TenantExportRead(SQLModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    tenant_id: uuid.UUID
    started_at: datetime
    finished_at: Optional[datetime]
    status: str
    storage_key: Optional[str]
    size_bytes: Optional[int]
    encryption_key_fingerprint: Optional[str]
    error_text: Optional[str]
    source: str


__all__ = [
    "SOURCE_MANUAL",
    "SOURCE_SCHEDULED",
    "STATUS_FAILURE",
    "STATUS_RUNNING",
    "STATUS_SUCCESS",
    "TenantExport",
    "TenantExportRead",
]
