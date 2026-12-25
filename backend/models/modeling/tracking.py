"""Per-step run metrics and the tables a model declares as its datasets.

Datasets stay ordinary Lodge tables and run outputs stay ordinary Lodge tables.
Neither is copied here: a link row names a table, and a metric row names a run.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import BigInteger, CheckConstraint, Column, DateTime, Float, ForeignKey, Index
from sqlmodel import Field, SQLModel, UniqueConstraint

from backend.models.base import ProjectBranchMixin, TenantMixin, TimestampMixin, UUIDMixin

#: Roles a declared dataset can take; they match the run input roles of the same name.
DATASET_ROLES = ("train", "evaluation", "context")


class ModelRunMetric(UUIDMixin, TenantMixin, ProjectBranchMixin, SQLModel, table=True):
    """One value of one named metric at one step of a run."""

    __tablename__ = "model_run_metrics"
    __table_args__ = (
        UniqueConstraint("run_id", "name", "step", name="uq_model_run_metrics_point"),
        CheckConstraint("step >= 0", name="ck_model_run_metrics_step"),
    )

    run_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("model_runs.id", ondelete="CASCADE"), nullable=False)
    )
    name: str = Field(max_length=128)
    step: int = Field(sa_column=Column(BigInteger, nullable=False))
    value: float = Field(sa_column=Column(Float, nullable=False))
    logged_at: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))


class ModelDatasetLink(
    UUIDMixin, TimestampMixin, TenantMixin, ProjectBranchMixin, SQLModel, table=True
):
    """A table a model declares as a training, evaluation, or context dataset."""

    __tablename__ = "model_dataset_links"
    __table_args__ = (
        UniqueConstraint("model_id", "datatable_id", "role", name="uq_model_dataset_links_role"),
        CheckConstraint(
            "role IN ('train','evaluation','context')", name="ck_model_dataset_links_role"
        ),
        Index("ix_model_dataset_links_model", "model_id"),
    )

    model_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("model_assets.id", ondelete="CASCADE"), nullable=False)
    )
    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    datatable_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("data_tables.id", ondelete="CASCADE"), nullable=False, index=True
        )
    )
    role: str = Field(max_length=16)
    created_by: uuid.UUID = Field(
        sa_column=Column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    )


__all__ = ["DATASET_ROLES", "ModelDatasetLink", "ModelRunMetric"]
