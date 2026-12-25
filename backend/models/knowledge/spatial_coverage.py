"""Append-only sensor-ray evidence for explored physical space."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import CheckConstraint, Column, DateTime, Float, ForeignKey, Index
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import ProjectBranchMixin, TenantMixin, TimestampMixin, UUIDMixin


class SpatialCoverageEvidence(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    ProjectBranchMixin,
    SQLModel,
    table=True,
):
    """One immutable measured ray; unobserved space has no row."""

    __tablename__ = "spatial_coverage_evidence"
    __table_args__ = (
        Index(
            "uq_spatial_coverage_evidence_claim",
            "site_model_id",
            "claim_fingerprint",
            "project_branch_id",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
        Index(
            "ix_spatial_coverage_evidence_time",
            "site_model_id",
            "observed_at",
            "id",
        ),
        Index(
            "ix_spatial_coverage_evidence_source_run",
            "source_operation_run_id",
        ),
        CheckConstraint(
            "terminal_kind IN ('clear','occupied')",
            name="ck_spatial_coverage_evidence_terminal_kind",
        ),
        CheckConstraint(
            "origin_x_m BETWEEN -1000000 AND 1000000 "
            "AND origin_y_m BETWEEN -1000000 AND 1000000 "
            "AND origin_z_m BETWEEN -1000000 AND 1000000 "
            "AND endpoint_x_m BETWEEN -1000000 AND 1000000 "
            "AND endpoint_y_m BETWEEN -1000000 AND 1000000 "
            "AND endpoint_z_m BETWEEN -1000000 AND 1000000",
            name="ck_spatial_coverage_evidence_metric_bounds",
        ),
        CheckConstraint(
            "NOT (origin_x_m = endpoint_x_m AND origin_y_m = endpoint_y_m "
            "AND origin_z_m = endpoint_z_m)",
            name="ck_spatial_coverage_evidence_nonzero_ray",
        ),
        CheckConstraint(
            "confidence IS NULL OR confidence BETWEEN 0 AND 1",
            name="ck_spatial_coverage_evidence_confidence",
        ),
        CheckConstraint(
            "claim_fingerprint ~ '^[0-9a-f]{64}$' AND payload_hash ~ '^[0-9a-f]{64}$'",
            name="ck_spatial_coverage_evidence_hashes",
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    )
    site_model_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("site_model_versions.id", ondelete="CASCADE"), nullable=False)
    )
    source_operation_run_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("ontology_operation_runs.id", ondelete="CASCADE"), nullable=False
        )
    )
    frame_entity_id: uuid.UUID = Field(nullable=False)
    observer_entity_id: uuid.UUID = Field(nullable=False)
    origin_x_m: float = Field(sa_column=Column(Float, nullable=False))
    origin_y_m: float = Field(sa_column=Column(Float, nullable=False))
    origin_z_m: float = Field(sa_column=Column(Float, nullable=False))
    endpoint_x_m: float = Field(sa_column=Column(Float, nullable=False))
    endpoint_y_m: float = Field(sa_column=Column(Float, nullable=False))
    endpoint_z_m: float = Field(sa_column=Column(Float, nullable=False))
    terminal_kind: str = Field(max_length=16)
    observed_at: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))
    confidence: Optional[float] = Field(default=None)
    source_locator: dict[str, Any] = Field(sa_column=Column(JSONB, nullable=False))
    claim_fingerprint: str = Field(max_length=64)
    payload_hash: str = Field(max_length=64)


__all__ = ["SpatialCoverageEvidence"]
