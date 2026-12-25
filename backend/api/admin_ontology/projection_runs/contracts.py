"""Contracts for admin ontology projection-run APIs."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class ProjectionRunSourceRead(BaseModel):
    asset_kind: str
    asset_id: uuid.UUID
    label: str
    source_materialization_id: uuid.UUID | None = None
    source_locator: dict[str, Any] | None = None


class ProjectionRunProjectorRead(BaseModel):
    projector_id: str
    projector_key: str
    label: str
    stage: str | None = None
    target_asset_key: str | None = None
    description: str | None = None


class ProjectionRunStageRead(BaseModel):
    stage: str
    status: str
    updated_at: str | None = None
    message: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)


class ProjectionRunCountsRead(BaseModel):
    canonical_entities: int = 0
    canonical_relationships: int = 0
    entity_contributions: int = 0
    relationship_contributions: int = 0
    property_provenance: int = 0
    entity_profiles: int = 0
    proposals: dict[str, int] = Field(default_factory=dict)


class ProjectionRunProofCheckRead(BaseModel):
    name: str
    label: str
    status: str
    message: str


class ProjectionRunProofRead(BaseModel):
    status: str
    covered_invariant_names: list[str]
    failed_invariant_names: list[str]
    missing_invariant_names: list[str]
    checks: list[ProjectionRunProofCheckRead]


class ProjectionRunObservabilityRead(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    source: ProjectionRunSourceRead
    policy_id: str | None
    trigger_kind: str
    projector: ProjectionRunProjectorRead
    write_scope: str
    actor_id: uuid.UUID | None
    status: str
    stages: list[ProjectionRunStageRead]
    counts: ProjectionRunCountsRead
    proof: ProjectionRunProofRead
    failure_summary: str | None
    failure_samples: list[str]
    started_at: datetime
    completed_at: datetime | None
    duration_seconds: float | None
    metadata_json: dict[str, Any]
    created_at: datetime
    updated_at: datetime


class ProjectionRunFunnelRead(BaseModel):
    """Extraction-funnel integers stamped on document extraction runs.

    All fields are None for runs that never stamped a funnel (non-extraction
    projectors, legacy rows)."""

    records_extracted: int | None = None
    records_parsed: int | None = None
    entities_bound: int | None = None
    entities_unbound: int | None = None
    relations_parsed: int | None = None
    edges_created: int | None = None


class ProjectionRunListItemRead(BaseModel):
    """Lean list-row shape: no metadata JSONB, no stage details, no proof."""

    id: uuid.UUID
    project_id: uuid.UUID
    source: ProjectionRunSourceRead
    policy_id: str | None
    trigger_kind: str
    projector: ProjectionRunProjectorRead
    status: str
    stages_compact: dict[str, str]
    counts: ProjectionRunCountsRead
    # False for a finished run that never stamped its counts (it failed
    # before completion, or predates stamping); its counts are then zeros
    # that mean "not recorded", not "nothing written".
    counts_stamped: bool = True
    funnel: ProjectionRunFunnelRead
    failure_summary: str | None
    started_at: datetime
    completed_at: datetime | None
    duration_seconds: float | None


class ProjectionRunSummaryRead(BaseModel):
    total: int
    running: int = 0
    completed: int = 0
    failed: int = 0
    completed_with_errors: int = 0
    other: int = 0
    latest_started_at: datetime | None = None


class ProjectionRunGroupCountsRead(BaseModel):
    total_assets: int = 0
    queued: int = 0
    running: int = 0
    completed: int = 0
    failed: int = 0
    blocked: int = 0
    unknown: int = 0


class ProjectionRunGroupAssetRead(BaseModel):
    asset_kind: str
    asset_id: uuid.UUID
    label: str
    target_asset_key: str | None = None
    partition_key: str | None = None
    execution_id: uuid.UUID | None = None
    status: str
    reason: str | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    updated_at: datetime | None = None


class ProjectionRunGroupRead(BaseModel):
    id: str
    project_id: uuid.UUID
    label: str
    trigger_kind: str
    status: str
    started_at: datetime
    completed_at: datetime | None = None
    duration_seconds: float | None = None
    counts: ProjectionRunGroupCountsRead
    assets: list[ProjectionRunGroupAssetRead]
    metadata_json: dict[str, Any] = Field(default_factory=dict)


class ProjectionRunListRead(BaseModel):
    """Keyset-paginated run list. ``summary``/``groups``/``total`` are computed
    on the first page only (``cursor`` absent); follow-up pages carry items and
    the next cursor."""

    items: list[ProjectionRunListItemRead]
    groups: list[ProjectionRunGroupRead] = Field(default_factory=list)
    summary: ProjectionRunSummaryRead | None = None
    total: int | None = None
    next_cursor: str | None = None


class ProjectionRunPurgeScopeRequest(BaseModel):
    projector_id: str | None = Field(default=None, max_length=160)
    write_scope: str | None = Field(default=None, max_length=256)


class ProjectionRunPurgeRequest(ProjectionRunPurgeScopeRequest):
    confirm_write_scope: str = Field(max_length=256)


class ProjectionRunPurgeCountsRead(BaseModel):
    relationship_contributions: int = 0
    canonical_relationships: int = 0
    property_provenance: int = 0
    graph_fact_proposals_superseded: int = 0
    graph_fact_proposals_protected: int = 0


class ProjectionRunPurgePreviewRead(BaseModel):
    run_id: uuid.UUID
    project_id: uuid.UUID
    projector_id: str
    write_scope: str
    counts: ProjectionRunPurgeCountsRead
    warnings: list[str] = Field(default_factory=list)


class ProjectionRunPurgeResultRead(ProjectionRunPurgePreviewRead):
    purged: bool = True


class ProjectionRunPurgeHistoryRequest(BaseModel):
    """Manual retention purge over a project's projection-run history.

    Exactly one of ``older_than_days`` / ``before`` selects the cutoff.
    ``statuses`` optionally narrows which runs are eligible; the newest
    run per source asset + projector is always protected regardless.
    ``dry_run`` returns the would-delete count without deleting.
    """

    project_id: uuid.UUID
    older_than_days: int | None = Field(default=None, ge=1)
    before: datetime | None = None
    statuses: list[str] | None = None
    dry_run: bool = False


class ProjectionRunPurgeHistoryRead(BaseModel):
    deleted: int
    cutoff: datetime


@dataclass(frozen=True)
class ProjectionRunFilters:
    tenant_id: uuid.UUID | None
    project_id: uuid.UUID | None
    run_id: uuid.UUID | None
    status_filter: str | None
    source_asset_kind: str | None
    source_asset_id: uuid.UUID | None
    projector_id: str | None
