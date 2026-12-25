"""Append-only provider usage samples for model runs."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import BigInteger, CheckConstraint, Column, DateTime, ForeignKey, Index
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel, UniqueConstraint

from backend.models.base import ProjectBranchMixin, TenantMixin, UUIDMixin


class ModelRunTelemetrySample(
    UUIDMixin,
    TenantMixin,
    ProjectBranchMixin,
    SQLModel,
    table=True,
):
    """Append-only provider usage sample used for cost and capacity reconciliation."""

    __tablename__ = "model_run_telemetry_samples"
    __table_args__ = (
        UniqueConstraint("run_id", "provider_sample_id", name="uq_model_run_telemetry_provider"),
        CheckConstraint("instance_count >= 0", name="ck_model_telemetry_instances"),
        CheckConstraint("cpu_seconds >= 0", name="ck_model_telemetry_cpu"),
        CheckConstraint("memory_gib_seconds >= 0", name="ck_model_telemetry_memory"),
        CheckConstraint("gpu_seconds >= 0", name="ck_model_telemetry_gpu"),
        CheckConstraint(
            "billed_cost_microusd IS NULL OR billed_cost_microusd >= 0",
            name="ck_model_telemetry_cost",
        ),
        Index("ix_model_run_telemetry_time", "run_id", "observed_at"),
    )

    run_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("model_runs.id", ondelete="CASCADE"), nullable=False, index=True
        )
    )
    provider_sample_id: str = Field(max_length=256)
    observed_at: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))
    provider_status: str = Field(max_length=64)
    instance_count: int = Field(default=0, ge=0)
    cpu_seconds: float = Field(default=0.0, ge=0)
    memory_gib_seconds: float = Field(default=0.0, ge=0)
    gpu_seconds: float = Field(default=0.0, ge=0)
    billed_cost_microusd: Optional[int] = Field(default=None, sa_column=Column(BigInteger))
    metrics: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
