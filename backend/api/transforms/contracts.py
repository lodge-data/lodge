"""Request and response contracts for transform routes."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, Field


class TransformOperationSpecRead(BaseModel):
    kind: str
    label: str
    description: str
    managed_execution: bool
    allowed_transform_kinds: list[str]
    config_schema: dict[str, Any]


class TransformInputIssue(BaseModel):
    index: int
    code: str
    message: str


class RunTransformResponse(BaseModel):
    """Result of a successful execution.

    ``row_count`` is the actual number of rows in the materialized output.
    """

    transform_id: uuid.UUID
    output_datatable_id: uuid.UUID
    pg_table_name: str
    row_count: int
    warnings: list[str] = Field(default_factory=list)


class DebugTransformResponse(BaseModel):
    """Response from a debug / dry-run execution."""

    transform_id: uuid.UUID
    kind: str
    preview_rows: list[dict[str, Any]]
    explain_plan: str | None = None
    captured_stdout: str | None = None
    error: str | None = None


class SnapshotRequest(BaseModel):
    """Optional body for manual transform checkpoints."""

    label: Optional[str] = Field(default=None, max_length=256)


class TransformUsageResponse(BaseModel):
    """Wire-shape for per-transform usage aggregates."""

    total_runs: int
    success_runs: int
    error_runs: int
    avg_duration_ms: int
    total_duration_ms: int
    total_output_rows: int
    last_run_at: datetime | None
    since: datetime
    since_days: int


class TransformLineageAssetRef(BaseModel):
    """Display reference for an asset participating in transform execution."""

    kind: str
    id: uuid.UUID
    name: str


class TransformExecutionVersionRef(BaseModel):
    """Checkpoint linked to a run by timestamp."""

    id: uuid.UUID
    version_number: int
    label: str | None
    created_at: datetime


class TransformExecutionMaterializationRef(BaseModel):
    """Output materialization event associated with a run."""

    id: uuid.UUID
    asset_kind: str
    asset_id: uuid.UUID
    emitted_at: datetime
    row_count: int | None


class TransformExecutionLineageRun(BaseModel):
    """One transform execution with lineage anchors."""

    id: uuid.UUID
    kind: str
    outcome: str
    duration_ms: int
    output_row_count: int | None
    output_bytes: int | None
    runner_exit_code: int | None
    emitted_at: datetime
    created_by: uuid.UUID | None
    version: TransformExecutionVersionRef | None
    materialization: TransformExecutionMaterializationRef | None


class TransformExecutionLineageResponse(BaseModel):
    """Execution timeline read model for the transform editor."""

    transform_id: uuid.UUID
    transform_version: int
    inputs: list[TransformLineageAssetRef]
    output: TransformLineageAssetRef | None
    runs: list[TransformExecutionLineageRun]


class FilterSpecPayload(BaseModel):
    """POST body for compiling a structured filter spec into a transform."""

    display_name: str = Field(min_length=1, max_length=256)
    description: Optional[str] = Field(default=None, max_length=4096)
    spec: dict


class DependencyGraphNodeOut(BaseModel):
    id: uuid.UUID
    display_name: str
    kind: str
    output_asset_kind: str | None
    output_asset_id: uuid.UUID | None
    schedule_cron: str | None
    archived_at: datetime | None


class DependencyGraphEdgeOut(BaseModel):
    from_transform_id: uuid.UUID
    to_transform_id: uuid.UUID
    via_asset_kind: str
    via_asset_id: uuid.UUID


class DependencyGraphResponse(BaseModel):
    nodes: list[DependencyGraphNodeOut]
    edges: list[DependencyGraphEdgeOut]
