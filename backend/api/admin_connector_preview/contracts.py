"""Request and response models for admin connector previews."""

from __future__ import annotations

import uuid
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field


class PreviewRequest(BaseModel):
    project_id: uuid.UUID
    connector_type: str = Field(min_length=1, max_length=64)
    config_json: dict[str, Any] = Field(default_factory=dict)
    connector_id: Optional[uuid.UUID] = None
    sync_interval_minutes: Optional[int] = None


class ValidationIssue(BaseModel):
    field: Optional[str] = None
    message: str


class ValidationReport(BaseModel):
    ok: bool
    errors: list[ValidationIssue] = Field(default_factory=list)
    warnings: list[ValidationIssue] = Field(default_factory=list)


class PredictedTable(BaseModel):
    name: str
    exists: bool
    would_collide_with_connector_id: Optional[uuid.UUID] = None


class TriggeredPipeline(BaseModel):
    definition_id: uuid.UUID
    name: str
    trigger_id: uuid.UUID
    trigger_enabled: bool
    freshness_policy: dict[str, Any]


class TriggeredMapping(BaseModel):
    mapping_id: uuid.UUID
    datatable_name: str
    entity_type: Optional[str]
    status: str


class FreshnessProjection(BaseModel):
    sync_cadence_minutes: Optional[int]
    downstream_warn_minutes: Optional[int]
    downstream_fail_minutes: Optional[int]
    mismatch_warning: Optional[str] = None


class ShadowWarning(BaseModel):
    existing_connector_id: uuid.UUID
    existing_connector_name: str
    overlap: str


class QuotaProjection(BaseModel):
    est_syncs_per_month: Optional[int]
    notes: str


class PreviewResponse(BaseModel):
    validation: ValidationReport
    output_kinds: list[Literal["tables", "documents"]]
    predicted_tables: Optional[list[PredictedTable]]
    triggered_pipelines: list[TriggeredPipeline]
    triggered_mappings: list[TriggeredMapping]
    freshness_projection: FreshnessProjection
    shadow_warning: Optional[ShadowWarning]
    quota_projection: QuotaProjection
    sync_projection: QuotaProjection
