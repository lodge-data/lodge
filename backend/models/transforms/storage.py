"""Storage model and enum definitions for user-authored transforms."""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any, Optional

import sqlalchemy as sa
from sqlalchemy import CheckConstraint, Column, DateTime, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, Index, SQLModel, UniqueConstraint

from backend.models.base import (
    ArchiveMixin,
    TenantMixin,
    TimestampMixin,
    UUIDMixin,
)


class TransformKind(StrEnum):
    """Canonical transform types.

    New types land by adding an enum member plus a matching executor, never by
    rename, since the string value is the stable storage discriminator.
    """

    SQL = "sql"
    PYTHON = "python"


class TransformOperationKind(StrEnum):
    """Semantic transform categories."""

    CODE = "code"


MAX_SOURCE_CODE_BYTES = 1_048_576
MAX_OPERATION_CONFIG_BYTES = 64 * 1024
MAX_INPUTS = 128


class Transform(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    ArchiveMixin,
    SQLModel,
    table=True,
):
    """A project-scoped data transformation."""

    __tablename__ = "transforms"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "project_id",
            "display_name",
            "project_branch_id",
            name="uq_transform_project_name",
            postgresql_nulls_not_distinct=True,
        ),
        # Retired kinds stay in the DB constraint so legacy stored rows remain
        # readable; the enum no longer offers them and no executor runs them.
        CheckConstraint(
            "kind IN ('sql', 'python', 'notebook', 'managed')",
            name="ck_transform_kind",
        ),
        CheckConstraint(
            "operation_kind IN ('code')",
            name="ck_transform_operation_kind",
        ),
        Index(
            "ix_transform_project",
            "tenant_id",
            "project_id",
        ),
        Index(
            "ix_transform_output_asset",
            "tenant_id",
            "output_asset_kind",
            "output_asset_id",
        ),
    )

    project_id: uuid.UUID = Field(
        foreign_key="projects.id",
        ondelete="CASCADE",
        sa_column_kwargs={"nullable": False},
    )
    project_branch_id: Optional[uuid.UUID] = Field(
        default=None,
        foreign_key="project_branches.id",
        index=True,
    )
    display_name: str = Field(max_length=256)
    description: Optional[str] = Field(default=None, sa_column=Column(Text))
    kind: str = Field(max_length=32)
    operation_kind: str = Field(
        default=TransformOperationKind.CODE.value,
        max_length=64,
        sa_column_kwargs={"nullable": False, "server_default": TransformOperationKind.CODE.value},
    )
    operation_config: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    source_code: str = Field(default="", sa_column=Column(Text, nullable=False))
    inputs: list[dict[str, Any]] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default="[]"),
    )
    output_asset_kind: Optional[str] = Field(default=None, max_length=64)
    output_asset_id: Optional[uuid.UUID] = Field(default=None)
    version: int = Field(default=1, sa_column_kwargs={"nullable": False})
    created_by: Optional[uuid.UUID] = Field(
        default=None,
        foreign_key="users.id",
        ondelete="SET NULL",
        index=True,
    )
    schedule_cron: Optional[str] = Field(default=None, max_length=128)
    auto_rerun_on_upstream: bool = Field(
        default=False, sa_column_kwargs={"nullable": False, "server_default": "false"}
    )
    last_run_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    published_version_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            "published_version_id",
            sa.ForeignKey("asset_versions.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    published_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    published_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            "published_by",
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
