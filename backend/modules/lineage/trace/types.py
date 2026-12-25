"""Data types for bounded lineage trace results."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from backend.modules.assets import AssetKind
from backend.modules.lineage.staleness import StalenessStatus
from backend.modules.lineage.trace.traversal import LineageDirection


class TraceNodeState(StrEnum):
    AVAILABLE = "available"
    RESTRICTED = "restricted"
    DELETED = "deleted"


class TraceStatusCode(StrEnum):
    COMPLETE_PATH = "complete_path"
    PARTIAL_PATH = "partial_path"
    MISSING_PRODUCER = "missing_producer"
    UNAUTHORIZED_SEGMENT = "unauthorized_segment"
    STALE_SEGMENT = "stale_segment"
    DELETED_SEGMENT = "deleted_segment"
    DEPTH_LIMIT = "depth_limit"
    NODE_LIMIT = "node_limit"
    TIME_LIMIT = "time_limit"
    CYCLE = "cycle"


class TraceLocatorRole(StrEnum):
    AUTO = "auto"
    SOURCE = "source"
    TARGET = "target"
    EITHER = "either"


TraceSeverity = Literal["info", "warning", "critical"]


@dataclass(frozen=True)
class TraceStatus:
    code: TraceStatusCode
    severity: TraceSeverity
    message: str
    node_kind: AssetKind | None = None
    node_id: uuid.UUID | None = None
    edge_id: uuid.UUID | None = None


@dataclass(frozen=True)
class TraceNode:
    kind: AssetKind
    id: uuid.UUID
    depth: int
    project_id: uuid.UUID | None
    accessible: bool
    state: TraceNodeState
    staleness: StalenessStatus
    latest_materialization_id: uuid.UUID | None = None
    latest_materialized_at: datetime | None = None
    latest_run_id: uuid.UUID | None = None


@dataclass(frozen=True)
class TraceEdge:
    id: uuid.UUID
    upstream_kind: AssetKind
    upstream_id: uuid.UUID
    downstream_kind: AssetKind
    downstream_id: uuid.UUID
    edge_type: str
    locator: dict[str, Any] | None
    target_locator: dict[str, Any] | None
    emitter_kind: str
    model_id: str | None
    conversation_id: uuid.UUID | None
    created_by: uuid.UUID | None
    created_at: datetime
    edge_metadata: dict[str, Any] | None
    status_codes: tuple[TraceStatusCode, ...] = ()
    # Source snapshots pinned on the edge (``asset_edge_snapshots``).
    source_snapshot_count: int = 0
    latest_source_transaction_id: uuid.UUID | None = None


@dataclass(frozen=True)
class TraceLimits:
    depth: int
    max_nodes: int
    max_ms: int
    elapsed_ms: int
    depth_limit_reached: bool = False
    node_limit_reached: bool = False
    time_limit_reached: bool = False


@dataclass(frozen=True)
class TraceResult:
    origin: TraceNode
    nodes: list[TraceNode]
    edges: list[TraceEdge]
    statuses: list[TraceStatus]
    limits: TraceLimits
    direction: LineageDirection
    locator: dict[str, Any] | None = None


@dataclass(frozen=True)
class RawTraceNode:
    kind: AssetKind
    id: uuid.UUID
    depth: int


@dataclass
class TraceLimitFlags:
    depth_limit_reached: bool = False
    node_limit_reached: bool = False
    time_limit_reached: bool = False
    cycle_detected: bool = False
    matched_first_hop_upstream: bool = False
