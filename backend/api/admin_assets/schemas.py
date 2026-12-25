"""Schemas for admin asset registry routes."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, Field, model_validator

from backend.models.assets.materialization_policies import AssetMaterializationPolicyRead
from backend.modules.assets import AssetKind

# ---------------------------------------------------------------------
# Response shapes
# ---------------------------------------------------------------------


class PartitionShape(BaseModel):
    """Lightweight partition descriptor for the UI. Hides the
    runtime dataclass machinery (DynamicPartitionsSpec /
    PartitionSpec) and just reports kind + name."""

    kind: str  # "dynamic" | "static" | "none"
    name: Optional[str] = None


class AssetRow(BaseModel):
    """One row in the registry list response."""

    key: str
    description: Optional[str]
    group: Optional[str]
    deps: list[str]
    partitions: PartitionShape
    policy: AssetMaterializationPolicyRead


class AssetListResponse(BaseModel):
    assets: list[AssetRow]


class AssetDetailResponse(AssetRow):
    """Same shape as AssetRow today; reserved for future expansion
    (e.g. freshness_sla, recent run summaries) without breaking the
    list endpoint's contract."""


class PartitionKeysResponse(BaseModel):
    asset_key: str
    dimension: Optional[str]  # None when asset is unpartitioned
    partition_kind: str  # "dynamic" | "static" | "none"
    keys: list[str]
    total_count: int  # full key count, regardless of ``limit``
    truncated: bool  # True when ``len(keys) < total_count``


class MaterializationRow(BaseModel):
    id: uuid.UUID
    asset_kind: str  # the lineage AssetKind value (separate enum from asset_graph keys)
    asset_id: uuid.UUID
    run_id: Optional[uuid.UUID]
    emitted_at: str  # ISO-8601
    metadata_json: Optional[dict[str, Any]]


class MaterializationsResponse(BaseModel):
    asset_key: str
    rows: list[MaterializationRow]


class StaleMaterializationRow(BaseModel):
    asset_kind: AssetKind
    asset_id: uuid.UUID
    asset_name: Optional[str]
    project_id: Optional[uuid.UUID]
    latest_materialized_at: Optional[datetime]
    upstream_kind: AssetKind
    upstream_id: uuid.UUID
    upstream_name: Optional[str]
    upstream_latest_materialized_at: datetime
    edge_type: str
    repair_asset_key: Optional[str]
    repair_partition_key: Optional[str]


class StaleMaterializationsResponse(BaseModel):
    rows: list[StaleMaterializationRow]
    total: int
    truncated: bool


class MaterializeRequest(BaseModel):
    """Request body for ``POST /admin/assets/{key}/materialize``."""

    partition_key: Optional[str] = Field(
        default=None,
        max_length=256,
        description=(
            "Partition key when the target asset is dynamically "
            "partitioned. Must match the convention the asset's "
            "compute fn expects (typically a UUID string). Cascades "
            "to upstream assets sharing the same partition dimension."
        ),
    )


class AssetRunResultResponse(BaseModel):
    """One row from the runner's per-asset result tuple. Exposed
    as-is so the admin UI can render success/fail/skip + error +
    duration without losing detail."""

    key: str
    status: str  # "queued" | "success" | "failed" | "skipped_upstream_failed"
    error: Optional[str] = None
    duration_ms: int


class MaterializeResponse(BaseModel):
    asset_key: str
    partition_key: Optional[str]
    succeeded: int
    failed: int
    skipped: int
    per_asset: list[AssetRunResultResponse]


class AssetGraphExecutionRow(BaseModel):
    id: uuid.UUID
    tenant_id: Optional[uuid.UUID]
    asset_key: str
    partition_key: Optional[str]
    source: str
    status: str
    attempts: int
    max_attempts: int
    next_attempt_at: datetime
    dead_lettered_at: Optional[datetime]
    last_error: Optional[str]
    last_started_at: Optional[datetime]
    last_finished_at: Optional[datetime]
    created_at: datetime
    retryable: bool
    cancellable: bool
    stage: Optional[str]
    rows_processed: int
    rows_total: int
    active_stage_started_at: Optional[datetime]
    active_stage_heartbeat_at: Optional[datetime]
    telemetry: dict[str, Any]


class AssetGraphExecutionGroup(BaseModel):
    asset_key: str
    source: str
    status: str
    count: int
    oldest_created_at: datetime
    oldest_next_attempt_at: Optional[datetime]
    oldest_running_started_at: Optional[datetime]
    newest_updated_at: datetime


class AssetGraphExecutionSummary(BaseModel):
    matching_total: int
    status_counts: dict[str, int]
    due_count: int
    retryable_count: int
    cancellable_count: int
    oldest_queued_at: Optional[datetime]
    oldest_due_at: Optional[datetime]
    oldest_running_started_at: Optional[datetime]
    newest_updated_at: Optional[datetime]
    groups: list[AssetGraphExecutionGroup]
    groups_truncated: bool


class AssetGraphExecutionsResponse(BaseModel):
    rows: list[AssetGraphExecutionRow]
    total: int
    truncated: bool
    summary: AssetGraphExecutionSummary


class AssetGraphOpsDashboardResponse(BaseModel):
    generated_at: datetime
    asset_count: int
    dependency_edge_count: int
    backfill_capable_asset_count: int
    dynamic_partition_key_count: int
    latest_materialized_at: Optional[datetime]
    materialization_lag_seconds: Optional[int]
    stale_node_count: int
    queued_execution_count: int
    running_execution_count: int
    dead_letter_execution_count: int
    succeeded_execution_count: int


class BackfillRequest(BaseModel):
    """Request body for ``POST /admin/assets/{key}/backfill``."""

    dry_run: bool = Field(
        default=True,
        description="When true, return the scoped execution plan without running computes.",
    )
    cascade: bool = Field(
        default=False,
        description="Include eligible downstream partitioned assets.",
    )
    since: Optional[datetime] = Field(
        default=None,
        description="Inclusive window start for time-partitioned assets.",
    )
    until: Optional[datetime] = Field(
        default=None,
        description="Exclusive window end for time-partitioned assets.",
    )
    project_id: Optional[uuid.UUID] = Field(
        default=None,
        description="Optional project scope for dynamic partition backfills.",
    )
    partition_keys: Optional[list[str]] = Field(
        default=None,
        max_length=200,
        description="Optional explicit dynamic partition keys to backfill.",
    )
    limit: int = Field(
        default=100,
        ge=1,
        le=500,
        description="Maximum dynamic partition keys to plan when partition_keys is omitted.",
    )

    @model_validator(mode="after")
    def _validate_window(self) -> "BackfillRequest":
        if (self.since is None) != (self.until is None):
            raise ValueError("since and until must be supplied together")
        if self.since is not None and self.until is not None and self.since >= self.until:
            raise ValueError("until must be after since")
        if self.partition_keys is not None:
            normalized = [k.strip() for k in self.partition_keys]
            if any(not k for k in normalized):
                raise ValueError("partition_keys must not contain empty values")
            if len(set(normalized)) != len(normalized):
                raise ValueError("partition_keys must be unique")
            self.partition_keys = normalized
        return self


class BackfillPlannedPartition(BaseModel):
    key: str
    partition_key: str


class BackfillResponse(BaseModel):
    asset_key: str
    dry_run: bool
    cascade: bool
    tenant_id: Optional[uuid.UUID]
    project_id: Optional[uuid.UUID]
    partition_kind: str
    planned: list[BackfillPlannedPartition]
    total: int
    succeeded: int
    failed: int
    per_partition: list[PartitionRunResultResponse]


class PartitionRunResultResponse(BaseModel):
    key: str
    partition_key: str
    status: str
    duration_ms: int
    error: Optional[str] = None
