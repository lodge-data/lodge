"""Deployment-wide public model identities and project-owned inference bindings."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import ProjectBranchMixin, TenantMixin, TimestampMixin, UUIDMixin


class PlatformModelPublication(UUIDMixin, TimestampMixin, SQLModel, table=True):
    """An immutable, explicitly published artifact; contains no consumer inputs."""

    __tablename__ = "platform_model_publications"
    __table_args__ = (
        CheckConstraint("role IN ('entity_extractor','entity_encoder','resolution_scorer')"),
        CheckConstraint("state IN ('available','unavailable')"),
    )
    name: str = Field(max_length=256)
    role: str = Field(max_length=64)
    state: str = Field(max_length=32)
    unavailable_reason: str | None = None
    specification: dict[str, Any] = Field(sa_column=Column(JSONB, nullable=False))
    provider_identity: dict[str, Any] = Field(sa_column=Column(JSONB, nullable=False))
    certification: dict[str, Any] = Field(sa_column=Column(JSONB, nullable=False))
    digest: str = Field(max_length=64)
    published_by: uuid.UUID = Field(
        sa_column=Column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    )
    withdrawn_at: datetime | None = Field(default=None, sa_column=Column(DateTime(timezone=True)))


class PlatformModelBinding(TenantMixin, ProjectBranchMixin, TimestampMixin, SQLModel, table=True):
    """A local deployment using public weights; never conveys platform project access."""

    __tablename__ = "platform_model_bindings"
    deployment_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("model_deployments.id", ondelete="CASCADE"), primary_key=True)
    )
    publication_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("platform_model_publications.id", ondelete="RESTRICT"),
            nullable=False,
            index=True,
        )
    )
    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    )
    publication_digest: str = Field(max_length=64)
