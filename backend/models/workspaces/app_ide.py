"""Persisted lifecycle state for governed app and model IDE sessions."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel
from sqlalchemy import CheckConstraint, Column, ForeignKey, Text
from sqlmodel import Field, Index, SQLModel

from backend.models.base import ProjectBranchMixin, TenantMixin, TimestampMixin, UUIDMixin

AppIdeSessionStatus = Literal["active", "stopped", "failed"]
AppIdeSyncStatus = Literal["materialized", "saved", "conflict", "failed", "stopped"]


class AppIdeSession(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    ProjectBranchMixin,
    SQLModel,
    table=True,
):
    """One actor-owned runtime tree for one branch-visible app workspace or model."""

    __tablename__ = "app_ide_sessions"
    __table_args__ = (
        CheckConstraint(
            "(workspace_id IS NOT NULL) <> (model_id IS NOT NULL)",
            name="ck_ide_session_target",
        ),
        Index(
            "ix_app_ide_sessions_active_lookup",
            "requested_workspace_id",
            "created_by",
            "project_branch_id",
            "status",
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    # Stable id from the route. On a project branch this remains the Main id
    # after the first save creates and rebinds to a physical working copy.
    requested_workspace_id: uuid.UUID = Field(index=True)
    workspace_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("app_workspaces.id", ondelete="CASCADE"),
            nullable=True,
            index=True,
        ),
    )
    model_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("model_assets.id", ondelete="CASCADE"), nullable=True, index=True
        ),
    )
    created_by: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    status: str = Field(default="active", max_length=32, index=True)
    sync_status: str = Field(default="materialized", max_length=32)
    sync_message: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    workspace_revision: int = Field(ge=1)
    exchange_token_hash: str = Field(max_length=64)
    workspace_path: str = Field(max_length=2048)
    expires_at: datetime = Field(index=True)
    # The Lodge origin allowed to frame this session's editor: the verified
    # tenant custom domain the session was opened from, or None for the
    # deployment's configured parent origin.
    parent_origin: Optional[str] = Field(default=None, max_length=300)
    renewed_at: datetime
    stopped_at: Optional[datetime] = Field(default=None, index=True)


class AppIdeSessionRead(BaseModel):
    id: uuid.UUID
    launch_url: str
    expires_at: datetime
    workspace_revision: int


class AppIdeSessionStatusRead(BaseModel):
    id: uuid.UUID
    status: str
    sync_status: str
    expires_at: datetime
    workspace_revision: int
    ready: bool


__all__ = [
    "AppIdeSession",
    "AppIdeSessionRead",
    "AppIdeSessionStatusRead",
    "AppIdeSessionStatus",
    "AppIdeSyncStatus",
]
