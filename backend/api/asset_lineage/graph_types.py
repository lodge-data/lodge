from __future__ import annotations

import uuid
from dataclasses import dataclass

from backend.modules.assets import AssetKind
from backend.modules.lineage import LineageNode


@dataclass(frozen=True)
class AssetLevelLineageEdge:
    id: uuid.UUID
    upstream_kind: AssetKind
    upstream_id: uuid.UUID
    downstream_kind: AssetKind
    downstream_id: uuid.UUID
    edge_type: str
    edge_count: int
    has_locator_provenance: bool
    granular_edge_sample_id: uuid.UUID


@dataclass(frozen=True)
class AssetLevelLineageResult:
    origin: LineageNode
    nodes: list[LineageNode]
    edges: list[AssetLevelLineageEdge]
    node_limit_reached: bool = False
    edge_limit_reached: bool = False
    time_limit_reached: bool = False
    elapsed_ms: int = 0
