"""Governed tenant, project, and model runtime defaults."""

from __future__ import annotations

import uuid
from typing import Optional

from sqlalchemy import CheckConstraint, Column, ForeignKey, Index, text
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin


class ModelRuntimePreference(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """Default job and serving profiles for one runtime-resolution scope."""

    __tablename__ = "model_runtime_preferences"
    __table_args__ = (
        Index(
            "uq_model_runtime_preferences_scope",
            "tenant_id",
            "project_id",
            "model_id",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
        CheckConstraint(
            "model_id IS NULL OR project_id IS NOT NULL",
            name="ck_model_runtime_preferences_model_scope",
        ),
        CheckConstraint(
            "compute_profile_id IS NOT NULL OR serving_profile_id IS NOT NULL",
            name="ck_model_runtime_preferences_has_default",
        ),
    )

    project_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), index=True),
    )
    model_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("model_assets.id", ondelete="CASCADE"), index=True),
    )
    compute_profile_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("model_compute_profiles.id", ondelete="RESTRICT"),
            index=True,
        ),
    )
    serving_profile_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("model_serving_profiles.id", ondelete="RESTRICT"),
            index=True,
        ),
    )
    updated_by: uuid.UUID = Field(
        sa_column=Column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    )
    enabled: bool = Field(
        default=True,
        sa_column_kwargs={"nullable": False, "server_default": text("true")},
    )


__all__ = ["ModelRuntimePreference"]
