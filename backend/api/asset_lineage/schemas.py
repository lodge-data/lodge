"""Response and helper shapes for asset lineage API routes."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, Field

from backend.modules.assets import AssetKind
from backend.modules.lineage import (
    LineageDirection,
    StalenessStatus,
    TraceNodeState,
    TraceStatusCode,
)


class LineageNodeOut(BaseModel):
    kind: AssetKind
    id: uuid.UUID
    depth: int
    project_id: uuid.UUID | None = None
    """The project the node belongs to; ``None`` if the asset row is missing."""
    accessible: bool = True
    """Whether the caller has access to ``project_id``."""
    name: str | None = None
    """User-facing display name, redacted or absent when unavailable."""
    avatar_url: str | None = None
    """Serve URL for the asset's own picture, or ``None`` when it has none.
    Batched with the rest of the graph rather than resolved per node, and
    ``None`` for inaccessible neighbours along with everything else about
    them."""


class LineageEdgeOut(BaseModel):
    id: uuid.UUID
    upstream_kind: AssetKind
    upstream_id: uuid.UUID
    downstream_kind: AssetKind
    downstream_id: uuid.UUID
    edge_type: str
    edge_count: int = 1
    has_locator_provenance: bool = False
    granular_edge_sample_id: uuid.UUID | None = None


class LineageLimitsOut(BaseModel):
    depth: int
    max_nodes: int | None = None
    max_edges: int | None = None
    max_ms: int
    elapsed_ms: int
    node_limit_reached: bool = False
    edge_limit_reached: bool = False
    time_limit_reached: bool = False


class LineageResponse(BaseModel):
    origin: LineageNodeOut
    nodes: list[LineageNodeOut]
    edges: list[LineageEdgeOut]
    limits: LineageLimitsOut


class TraceStatusOut(BaseModel):
    code: TraceStatusCode
    severity: str
    message: str
    node_kind: AssetKind | None = None
    node_id: uuid.UUID | None = None
    edge_id: uuid.UUID | None = None


class TraceNodeOut(BaseModel):
    kind: AssetKind
    id: uuid.UUID
    depth: int
    project_id: uuid.UUID | None = None
    accessible: bool
    state: TraceNodeState
    staleness: StalenessStatus
    latest_materialization_id: uuid.UUID | None = None
    latest_materialized_at: datetime | None = None
    latest_run_id: uuid.UUID | None = None
    name: str | None = None
    """User-facing display name; ``None`` when restricted, deleted, or unnamed."""


class TraceEvidenceOut(BaseModel):
    kind: str = "lineage_edge"
    edge_id: uuid.UUID
    edge_type: str
    source_locator: dict | None = None
    target_locator: dict | None = None
    emitter_kind: str
    model_id: str | None = None
    conversation_id: uuid.UUID | None = None
    created_by: uuid.UUID | None = None
    created_at: datetime
    ai_provenance: dict | None = None
    # Source snapshots that re-observed this edge; a tabular row edge records
    # them as pins rather than in its source locator.
    source_snapshot_count: int = 0
    latest_source_transaction_id: uuid.UUID | None = None


class TraceEdgeOut(BaseModel):
    id: uuid.UUID
    upstream_kind: AssetKind
    upstream_id: uuid.UUID
    downstream_kind: AssetKind
    downstream_id: uuid.UUID
    edge_type: str
    edge_count: int = 1
    locator: dict | None = None
    target_locator: dict | None = None
    emitter_kind: str
    model_id: str | None = None
    conversation_id: uuid.UUID | None = None
    created_by: uuid.UUID | None = None
    created_at: datetime
    ai_provenance: dict | None = None
    evidence: TraceEvidenceOut
    status_codes: list[TraceStatusCode] = Field(default_factory=list)


class TraceLimitsOut(BaseModel):
    depth: int
    max_nodes: int
    max_ms: int
    elapsed_ms: int
    depth_limit_reached: bool
    node_limit_reached: bool
    time_limit_reached: bool


class AssetTraceResponse(BaseModel):
    origin: TraceNodeOut
    nodes: list[TraceNodeOut]
    edges: list[TraceEdgeOut]
    statuses: list[TraceStatusOut]
    limits: TraceLimitsOut
    direction: LineageDirection
    locator: dict | None = None


class ProvenanceScanBucketOut(BaseModel):
    key: str
    label: str
    count: int = 0
    percent: float = 0.0


class ProvenanceScanMarkOut(BaseModel):
    edge_id: uuid.UUID
    locator: dict | None = None
    source_locator: dict | None = None
    origin_class: str
    mark_type: str
    traceability: str
    edge_type: str
    upstream_kind: AssetKind
    upstream_id: uuid.UUID
    upstream_name: str | None = None
    downstream_kind: AssetKind
    downstream_id: uuid.UUID
    downstream_name: str | None = None
    emitter_kind: str
    model_id: str | None = None
    conversation_id: uuid.UUID | None = None
    created_by: uuid.UUID | None = None
    created_at: datetime
    ai_provenance: dict | None = None
    coverage_units: int = 1
    status_codes: list[TraceStatusCode] = Field(default_factory=list)


class ProvenanceScanSummaryOut(BaseModel):
    ai_percent: float
    downstream_ai_percent: float
    unknown_percent: float
    exact_mark_count: int
    whole_asset_mark_count: int
    action_record_count: int
    total_mark_count: int
    basis: str
    coverage_unit: str = "lineage_edge"
    total_units: int = 0
    ai_units: int = 0
    downstream_ai_units: int = 0
    unknown_units: int = 0


class ProvenanceCoverageGapOut(BaseModel):
    unit_key: str
    locator: dict | None = None
    reason: str


class ProvenanceScanResponse(BaseModel):
    asset_kind: AssetKind
    asset_id: uuid.UUID
    summary: ProvenanceScanSummaryOut
    buckets: list[ProvenanceScanBucketOut]
    marks: list[ProvenanceScanMarkOut]
    coverage_gaps: list[ProvenanceCoverageGapOut] = Field(default_factory=list)
    statuses: list[TraceStatusOut]


class CitationOut(BaseModel):
    """One citation edge, source-or-target relative to the queried asset."""

    edge_id: uuid.UUID
    direction: str
    other_kind: AssetKind
    other_id: uuid.UUID
    other_name: str | None = None
    other_metadata: dict | None = None
    accessible: bool = True
    edge_type: str
    locator: dict | None = None
    target_locator: dict | None = None
    quote: str | None = Field(
        default=None,
        description=(
            "The exact passage a quotes_from citation cites, when the caller may read the "
            "cited document's content."
        ),
    )
    quote_withheld: bool = Field(
        default=False,
        description="True when the citation carries a quote this caller may not read.",
    )
    emitter_kind: str
    model_id: str | None = None
    conversation_id: uuid.UUID | None = None
    created_by: uuid.UUID | None = None


class CitationsResponse(BaseModel):
    asset_kind: AssetKind
    asset_id: uuid.UUID
    citations: list[CitationOut]
    limit: int = 100
    offset: int = 0
    has_more: bool = False


class CitationCorrectionCreate(BaseModel):
    """Request body for ``POST /api/citations/{edge_id}/corrections``."""

    note: str | None = Field(
        default=None,
        max_length=4000,
        description=(
            "Optional free-text reason. The user's own words for why the "
            "citation is wrong — admin tooling reads this to triage the "
            "disagreement queue."
        ),
    )


class CitationCorrectionOut(BaseModel):
    id: uuid.UUID
    edge_id: uuid.UUID
    note: str | None = None
    created_by: uuid.UUID | None = None


__all__ = [
    "AssetTraceResponse",
    "CitationCorrectionCreate",
    "CitationCorrectionOut",
    "CitationOut",
    "CitationsResponse",
    "LineageEdgeOut",
    "LineageLimitsOut",
    "LineageNodeOut",
    "LineageResponse",
    "ProvenanceScanBucketOut",
    "ProvenanceCoverageGapOut",
    "ProvenanceScanMarkOut",
    "ProvenanceScanResponse",
    "ProvenanceScanSummaryOut",
    "TraceEdgeOut",
    "TraceEvidenceOut",
    "TraceLimitsOut",
    "TraceNodeOut",
    "TraceStatusOut",
]
