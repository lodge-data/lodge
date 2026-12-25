"""Connector sync preview model.

Each row tracks one preview job: a dry-run scan of what a connector sync
would do without actually downloading any files. The result column holds
a JSONB breakdown by category (new/modified/unchanged/skipped) plus cost
and time estimates derived from the model registry.
"""

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import Column, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import ProjectBranchMixin, TenantMixin, TimestampMixin, UUIDMixin


class ConnectorSyncPreview(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    ProjectBranchMixin,
    SQLModel,
    table=True,
):
    __tablename__ = "connector_sync_previews"

    connector_config_id: uuid.UUID = Field(foreign_key="connector_configs.id", index=True)
    requested_by: Optional[uuid.UUID] = Field(default=None, foreign_key="users.id")
    status: str = Field(default="pending", max_length=32)
    error_message: Optional[str] = Field(default=None, sa_column=Column(Text))
    started_at: Optional[datetime] = Field(default=None)
    completed_at: Optional[datetime] = Field(default=None)
    result: Optional[dict] = Field(default=None, sa_column=Column(JSONB))


class ConnectorSyncPreviewRead(SQLModel):
    id: uuid.UUID
    connector_config_id: uuid.UUID
    requested_by: Optional[uuid.UUID]
    status: str
    error_message: Optional[str] = None
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    result: Optional[dict[str, Any]] = None
    created_at: datetime
    updated_at: datetime
