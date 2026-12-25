"""Governed, versioned 3D site models linked to ontology entities."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import CheckConstraint, Column, DateTime, Float, ForeignKey, Index, Text, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import ProjectBranchMixin, TenantMixin, TimestampMixin, UUIDMixin


class SiteModelVersion(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    ProjectBranchMixin,
    SQLModel,
    table=True,
):
    """One immutable source archive and its validated renderable version."""

    __tablename__ = "site_model_versions"
    __table_args__ = (
        Index("ix_site_model_project_facility", "project_id", "facility_entity_id"),
        Index(
            "ix_site_model_facility_observed",
            "project_id",
            "facility_entity_id",
            "observed_at",
        ),
        CheckConstraint(
            "status IN ('queued','validating','ready','failed','cancelled')",
            name="ck_site_model_status",
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    )
    facility_entity_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("entities.id", ondelete="CASCADE"), nullable=False)
    )
    source_file_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("files.id", ondelete="RESTRICT"), nullable=False)
    )
    created_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
    )
    name: str = Field(max_length=256)
    version: int = Field(ge=1)
    source_format: str = Field(default="3d-tiles", max_length=32)
    status: str = Field(default="queued", max_length=24)
    observed_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        sa_column=Column(
            DateTime(timezone=True),
            nullable=False,
            server_default=func.now(),
        ),
        description="World time represented by this immutable geometry revision.",
    )
    progress: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    manifest: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    error: Optional[str] = Field(default=None, sa_column=Column(Text))
    cancel_requested_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    activated_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )


class SiteModelEntityGeometry(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    ProjectBranchMixin,
    SQLModel,
    table=True,
):
    """Immutable render geometry owned by one entity in a site-model version."""

    __tablename__ = "site_model_entity_geometries"
    __table_args__ = (
        Index(
            "uq_site_model_entity_geometry",
            "site_model_id",
            "entity_id",
            "project_branch_id",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
        CheckConstraint(
            "geometry_kind IN ('box','glb')",
            name="ck_site_model_entity_geometry_kind",
        ),
        CheckConstraint(
            "render_mode IN ('overlay_and_reconstruction','reconstruction_only')",
            name="ck_site_model_entity_geometry_render_mode",
        ),
        CheckConstraint(
            "(geometry_kind = 'box' AND source_file_id IS NULL "
            "AND storage_path IS NULL AND width_m IS NOT NULL "
            "AND depth_m IS NOT NULL AND height_m IS NOT NULL) "
            "OR (geometry_kind = 'glb' AND source_file_id IS NOT NULL "
            "AND source_content_hash IS NOT NULL AND storage_path IS NOT NULL "
            "AND width_m IS NULL AND depth_m IS NULL AND height_m IS NULL)",
            name="ck_site_model_entity_geometry_payload",
        ),
        CheckConstraint(
            "width_m IS NULL OR (width_m > 0 AND width_m <= 1000000)",
            name="ck_site_model_entity_geometry_width",
        ),
        CheckConstraint(
            "depth_m IS NULL OR (depth_m > 0 AND depth_m <= 1000000)",
            name="ck_site_model_entity_geometry_depth",
        ),
        CheckConstraint(
            "height_m IS NULL OR (height_m > 0 AND height_m <= 1000000)",
            name="ck_site_model_entity_geometry_height",
        ),
        CheckConstraint(
            "(bounds_center_x_m IS NULL AND bounds_center_y_m IS NULL "
            "AND bounds_center_z_m IS NULL AND bounds_width_m IS NULL "
            "AND bounds_depth_m IS NULL AND bounds_height_m IS NULL) OR "
            "(bounds_center_x_m IS NOT NULL AND bounds_center_y_m IS NOT NULL "
            "AND bounds_center_z_m IS NOT NULL "
            "AND bounds_center_x_m BETWEEN -1000000 AND 1000000 "
            "AND bounds_center_y_m BETWEEN -1000000 AND 1000000 "
            "AND bounds_center_z_m BETWEEN -1000000 AND 1000000 "
            "AND bounds_width_m > 0 AND bounds_width_m <= 1000000 "
            "AND bounds_depth_m > 0 AND bounds_depth_m <= 1000000 "
            "AND bounds_height_m > 0 AND bounds_height_m <= 1000000 "
            "AND bounds_error IS NULL)",
            name="ck_site_model_entity_geometry_bounds",
        ),
        CheckConstraint(
            "review_status IN ('accepted','proposed','rejected','superseded','manual_asserted')",
            name="ck_site_model_entity_geometry_review_status",
        ),
        CheckConstraint(
            "confidence IS NULL OR confidence BETWEEN 0 AND 1",
            name="ck_site_model_entity_geometry_confidence",
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    )
    site_model_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("site_model_versions.id", ondelete="CASCADE"), nullable=False)
    )
    entity_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("entities.id", ondelete="CASCADE"), nullable=False)
    )
    geometry_kind: str = Field(max_length=32)
    render_mode: str = Field(default="overlay_and_reconstruction", max_length=32)
    source_file_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("files.id", ondelete="RESTRICT"), nullable=True),
    )
    source_content_hash: Optional[str] = Field(default=None, max_length=128)
    storage_path: Optional[str] = Field(default=None, max_length=512)
    visual_node_paths: list[list[str]] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default="[]"),
    )
    visual_node_bindings: list[dict[str, Any]] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default="[]"),
        description="Governed one-to-one mappings from addressable GLB node paths to entities.",
    )
    visual_node_frames: list[dict[str, Any]] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default="[]"),
        description="Immutable metric frames derived for bound nodes from source GLB transforms.",
    )
    width_m: Optional[float] = Field(default=None, sa_column=Column(Float, nullable=True))
    depth_m: Optional[float] = Field(default=None, sa_column=Column(Float, nullable=True))
    height_m: Optional[float] = Field(default=None, sa_column=Column(Float, nullable=True))
    bounds_center_x_m: Optional[float] = Field(default=None, sa_column=Column(Float, nullable=True))
    bounds_center_y_m: Optional[float] = Field(default=None, sa_column=Column(Float, nullable=True))
    bounds_center_z_m: Optional[float] = Field(default=None, sa_column=Column(Float, nullable=True))
    bounds_width_m: Optional[float] = Field(default=None, sa_column=Column(Float, nullable=True))
    bounds_depth_m: Optional[float] = Field(default=None, sa_column=Column(Float, nullable=True))
    bounds_height_m: Optional[float] = Field(default=None, sa_column=Column(Float, nullable=True))
    bounds_error: Optional[str] = Field(default=None, max_length=512)
    projection_run_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("ontology_projection_runs.id", ondelete="CASCADE"), nullable=False
        )
    )
    projector_id: str = Field(max_length=160)
    write_scope: str = Field(max_length=256)
    confidence: Optional[float] = Field(default=None)
    review_status: str = Field(default="accepted", max_length=32)


class SpatialFrameTransform(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    ProjectBranchMixin,
    SQLModel,
    table=True,
):
    """A time-indexed child-to-parent transform between ontology entity frames."""

    __tablename__ = "spatial_frame_transforms"
    __table_args__ = (
        Index(
            "ix_spatial_frame_transform_model_child_time",
            "site_model_id",
            "child_entity_id",
            "observed_at",
        ),
        Index(
            "ix_spatial_frame_transform_source_claim_lookup",
            "site_model_id",
            "write_scope",
            "observed_at",
            "project_branch_id",
            postgresql_where=text("source_locator IS NOT NULL AND observed_at IS NOT NULL"),
        ),
        Index(
            "uq_spatial_frame_transform_observation",
            "site_model_id",
            "child_entity_id",
            "claim_fingerprint",
            "project_branch_id",
            unique=True,
            postgresql_nulls_not_distinct=True,
            postgresql_where=text("observed_at IS NOT NULL"),
        ),
        Index(
            "uq_spatial_frame_transform_static",
            "site_model_id",
            "child_entity_id",
            "project_branch_id",
            unique=True,
            postgresql_nulls_not_distinct=True,
            postgresql_where=text("observed_at IS NULL"),
        ),
        CheckConstraint(
            "child_entity_id <> parent_entity_id",
            name="ck_spatial_frame_transform_distinct_frames",
        ),
        CheckConstraint(
            "x_m BETWEEN -1000000 AND 1000000 "
            "AND y_m BETWEEN -1000000 AND 1000000 "
            "AND z_m BETWEEN -1000000 AND 1000000",
            name="ck_spatial_frame_transform_metric_bounds",
        ),
        CheckConstraint(
            "qx BETWEEN -1 AND 1 AND qy BETWEEN -1 AND 1 "
            "AND qz BETWEEN -1 AND 1 AND qw BETWEEN -1 AND 1",
            name="ck_spatial_frame_transform_quaternion_components",
        ),
        CheckConstraint(
            "qx * qx + qy * qy + qz * qz + qw * qw BETWEEN 0.999999 AND 1.000001",
            name="ck_spatial_frame_transform_unit_quaternion",
        ),
        CheckConstraint(
            "confidence IS NULL OR confidence BETWEEN 0 AND 1",
            name="ck_spatial_frame_transform_confidence",
        ),
        CheckConstraint(
            "review_status IN ('accepted','proposed','rejected','superseded','manual_asserted')",
            name="ck_spatial_frame_transform_review_status",
        ),
        CheckConstraint(
            "uncertainty IS NULL OR jsonb_typeof(uncertainty) = 'object'",
            name="ck_spatial_frame_transform_uncertainty_object",
        ),
        CheckConstraint(
            "(observed_at IS NULL AND claim_fingerprint IS NULL) OR "
            "(observed_at IS NOT NULL AND claim_fingerprint ~ '^[0-9a-f]{64}$')",
            name="ck_spatial_frame_transform_claim_fingerprint",
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    )
    site_model_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("site_model_versions.id", ondelete="CASCADE"), nullable=False)
    )
    child_entity_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("entities.id", ondelete="CASCADE"), nullable=False)
    )
    parent_entity_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("entities.id", ondelete="CASCADE"), nullable=False)
    )
    x_m: float = Field(sa_column=Column(Float, nullable=False))
    y_m: float = Field(sa_column=Column(Float, nullable=False))
    z_m: float = Field(sa_column=Column(Float, nullable=False))
    qx: float = Field(default=0.0, sa_column=Column(Float, nullable=False))
    qy: float = Field(default=0.0, sa_column=Column(Float, nullable=False))
    qz: float = Field(default=0.0, sa_column=Column(Float, nullable=False))
    qw: float = Field(default=1.0, sa_column=Column(Float, nullable=False))
    observed_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
        description="World time for an observed transform; NULL denotes a static transform.",
    )
    source_locator: Optional[dict[str, Any]] = Field(default=None, sa_column=Column(JSONB))
    uncertainty: Optional[dict[str, Any]] = Field(
        default=None, sa_column=Column(JSONB(none_as_null=True))
    )
    claim_fingerprint: Optional[str] = Field(default=None, max_length=64)
    projection_run_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("ontology_projection_runs.id", ondelete="CASCADE"), nullable=False
        )
    )
    projector_id: str = Field(max_length=160)
    write_scope: str = Field(max_length=256)
    confidence: Optional[float] = Field(default=None)
    review_status: str = Field(default="accepted", max_length=32)


class SpatialWorldSnapshot(
    UUIDMixin,
    TenantMixin,
    ProjectBranchMixin,
    SQLModel,
    table=True,
):
    """Append-only, content-hashed world state captured for replay or simulation."""

    __tablename__ = "spatial_world_snapshots"
    __table_args__ = (
        Index(
            "ix_spatial_world_snapshot_model_captured",
            "site_model_id",
            "captured_at",
        ),
        Index(
            "ix_spatial_world_snapshot_project_captured",
            "tenant_id",
            "project_id",
            "captured_at",
        ),
        Index(
            "ix_spatial_world_snapshots_source_operation_run_id",
            "source_operation_run_id",
        ),
        CheckConstraint(
            "schema_version > 0",
            name="ck_spatial_world_snapshot_schema_version",
        ),
        CheckConstraint(
            "entity_count >= 1 AND relationship_count >= 0",
            name="ck_spatial_world_snapshot_counts",
        ),
        CheckConstraint(
            "content_hash ~ '^[0-9a-f]{64}$'",
            name="ck_spatial_world_snapshot_content_hash",
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    )
    site_model_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("site_model_versions.id", ondelete="RESTRICT"), nullable=False)
    )
    captured_at: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))
    captured_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
    )
    source_operation_run_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("ontology_operation_runs.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    label: Optional[str] = Field(default=None, max_length=256)
    schema_version: int = Field(default=1, ge=1)
    content_hash: str = Field(max_length=64)
    entity_count: int = Field(ge=1)
    relationship_count: int = Field(default=0, ge=0)
    snapshot: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False),
    )


class SpatialObservationEvidence(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    ProjectBranchMixin,
    SQLModel,
    table=True,
):
    """Append-only sensor evidence retained before or after identity resolution."""

    __tablename__ = "spatial_observation_evidence"
    __table_args__ = (
        Index(
            "uq_spatial_observation_evidence_claim",
            "site_model_id",
            "claim_fingerprint",
            "project_branch_id",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
        Index(
            "ix_spatial_observation_evidence_time",
            "site_model_id",
            "observed_at",
        ),
        Index(
            "ix_spatial_observation_evidence_source_run",
            "source_operation_run_id",
        ),
        CheckConstraint(
            "resolution_status IN ('resolved','ambiguous')",
            name="ck_spatial_observation_evidence_resolution_status",
        ),
        CheckConstraint(
            "(resolution_status = 'resolved' AND resolved_entity_id IS NOT NULL "
            "AND detection_id IS NULL AND jsonb_array_length(identity_candidates) = 0) OR "
            "(resolution_status = 'ambiguous' AND resolved_entity_id IS NULL "
            "AND detection_id IS NOT NULL "
            "AND jsonb_array_length(identity_candidates) BETWEEN 2 AND 32)",
            name="ck_spatial_observation_evidence_identity_shape",
        ),
        CheckConstraint(
            "x_m BETWEEN -1000000 AND 1000000 "
            "AND y_m BETWEEN -1000000 AND 1000000 "
            "AND z_m BETWEEN -1000000 AND 1000000",
            name="ck_spatial_observation_evidence_metric_bounds",
        ),
        CheckConstraint(
            "qx BETWEEN -1 AND 1 AND qy BETWEEN -1 AND 1 "
            "AND qz BETWEEN -1 AND 1 AND qw BETWEEN -1 AND 1 "
            "AND qx * qx + qy * qy + qz * qz + qw * qw BETWEEN 0.999999 AND 1.000001",
            name="ck_spatial_observation_evidence_unit_quaternion",
        ),
        CheckConstraint(
            "confidence IS NULL OR confidence BETWEEN 0 AND 1",
            name="ck_spatial_observation_evidence_confidence",
        ),
        CheckConstraint(
            "claim_fingerprint ~ '^[0-9a-f]{64}$' AND payload_hash ~ '^[0-9a-f]{64}$'",
            name="ck_spatial_observation_evidence_hashes",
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
    observer_entity_id: Optional[uuid.UUID] = Field(default=None, nullable=True)
    resolved_entity_id: Optional[uuid.UUID] = Field(default=None, nullable=True)
    detection_id: Optional[str] = Field(default=None, max_length=128)
    resolution_status: str = Field(max_length=16)
    identity_candidates: list[dict[str, Any]] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False),
    )
    x_m: float = Field(sa_column=Column(Float, nullable=False))
    y_m: float = Field(sa_column=Column(Float, nullable=False))
    z_m: float = Field(sa_column=Column(Float, nullable=False))
    qx: float = Field(sa_column=Column(Float, nullable=False))
    qy: float = Field(sa_column=Column(Float, nullable=False))
    qz: float = Field(sa_column=Column(Float, nullable=False))
    qw: float = Field(sa_column=Column(Float, nullable=False))
    observed_at: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))
    confidence: Optional[float] = Field(default=None)
    source_locator: dict[str, Any] = Field(sa_column=Column(JSONB, nullable=False))
    claim_fingerprint: str = Field(max_length=64)
    payload_hash: str = Field(max_length=64)


__all__ = [
    "SiteModelEntityGeometry",
    "SiteModelVersion",
    "SpatialFrameTransform",
    "SpatialObservationEvidence",
    "SpatialWorldSnapshot",
]
