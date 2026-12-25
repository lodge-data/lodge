"""Contracts and constants for persisted network graph projections."""

from __future__ import annotations

import math
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Sequence

if TYPE_CHECKING:
    from backend.modules.ontology.property_filters import PropertyFilter

NETWORK_GRAPH_PROJECTION_ASSET_KEY = "network_graph_projection"
NETWORK_GRAPH_PROJECTION_PARTITION_NAME = "network_graph_projects"
# The signature hashes this value (signature.py), so a change to the layout
# that does not change this constant leaves already-materialized projections
# matching their stored signature and holding coordinates the new code would
# never produce. Bump it with every physics change.
# Persisted ordering/group labels are deliberately stable per row.  They are
# not dense global ranks: an unrelated component may be added without
# renumbering every existing node and edge.  Changing this contract requires a
# full projection rebuild (the value is part of the graph signature).
NETWORK_GRAPH_RANKING_CONTRACT = "component_stable_v2"
# Node LOD scores reserve 16 bits for degree priority and 15 bits for the
# deterministic identity tie-breaker, staying within PostgreSQL INTEGER.
NETWORK_GRAPH_LOD_MAX_DEGREE = 65_535
# v10 replaces the bounded-SQL placement (a rank-spiral seed plus two
# neighbour-centroid smoothing passes) with a multilevel force-directed layout,
# so every graph -- including the 919k-node projections that used to be routed
# around the physics -- is laid out by the same d3-force engine. The value is
# hashed into the layout signature, so bumping it deliberately forces exactly
# one relayout of every project's graph.
NETWORK_GRAPH_LAYOUT_ALGORITHM = "multilevel_force_v10"
NETWORK_GRAPH_PROJECTION_ENTITY_TYPES: tuple[str, ...] = ()
NETWORK_GRAPH_PROJECTION_EXCLUDED_ENTITY_TYPES: frozenset[str] = frozenset()
NETWORK_GRAPH_PROJECTION_EXCLUDED_ENTITY_TYPE_PREFIXES = ("derived_",)
_GOLDEN_ANGLE = math.pi * (3.0 - math.sqrt(5.0))
# Canvas footprint one component is entitled to, and therefore how far apart
# the packer pushes unrelated structure.
_COMMUNITY_CLUSTER_MIN_RADIUS = 230.0
_COMMUNITY_CLUSTER_RADIUS_PER_SQRT_NODE = 58.0
_D3_INITIAL_RADIUS = 10.0
_D3_LINK_DISTANCE = 30.0
_D3_MANY_BODY_STRENGTH = -30.0
_D3_ALPHA_DECAY = 0.0228
_D3_VELOCITY_DECAY = 0.6
_D3_CHARGE_CHUNK_SIZE = 256
_D3_MAX_LINK_MULTIPLICITY = 24
# The Node process is given time proportional to the work it was handed; a
# fixed cap cannot serve both a 40-node component and a 900k-node level. The
# rate is ~15x the measured cost of a 900k-node Barnes-Hut tick, and the graph
# execution deadline is the real ceiling (see force_node.node_force_timeout).
_D3_FORCE_NODE_MIN_TIMEOUT_SECONDS = 120.0
_D3_FORCE_NODE_SECONDS_PER_MILLION_NODE_TICKS = 60.0
# Below this much remaining run budget the Node engine is not started at all.
# Handing it the last second of the budget guarantees a timeout, and a timeout
# is indistinguishable from "no Node here", which used to drop the whole batch
# onto the O(n^2) Python solver *after* the deadline had already passed.
_D3_FORCE_NODE_DEADLINE_FLOOR_SECONDS = 5.0
# Packed links let an 847k-node / 2.54M-link refinement run within this heap.
# Leave room for the Python parent and sibling worker in the shared container;
# V8's old-space limit does not bound total process or container RSS.
_D3_FORCE_NODE_HEAP_MB = 768
_D3_FORCE_NODE_MODULES_ENV = "LODGE_D3_FORCE_NODE_MODULES"
_D3_FORCE_NODE_BINARY_ENV = "LODGE_D3_FORCE_NODE_BINARY"
_D3_FORCE_LAYOUT_SCRIPT = Path(__file__).with_name("d3_force_layout.mjs")
_PYTHON_D3_FORCE_LAYOUT_NODE_LIMIT = 2_000
# Which solver produced a projection's coordinates. The two engines do not agree
# to the pixel, so the identity is hashed into the layout signature: a project
# laid out by the fallback must not keep approximation coordinates forever once
# the Node engine is back. The version is the pinned frontend dependency
# (frontend/package-lock.json), so upgrading d3-force-3d relays out the fleet.
NETWORK_GRAPH_LAYOUT_NODE_ENGINE = "node-d3-force-3d@3.0.6"
NETWORK_GRAPH_LAYOUT_PYTHON_ENGINE = "python-d3-force-approximation@1"
# Multilevel (sfdp / FM^3 family) layout. Coarsen until the graph fits in one
# converging simulation, solve it there, then interpolate down and refine.
_MULTILEVEL_COARSEST_NODE_LIMIT = 2_000
_MULTILEVEL_MAX_LEVELS = 32
_MULTILEVEL_MATCHING_ROUNDS = 6
# How much mutual matching must remove on its own before a rung is accepted
# without the stranded-sibling rescue. A perfect matching halves the level, so
# 0.6 means "matching did most of what matching can do". It is deliberately not
# near 1: a rung that removes 8% still satisfies a 0.92 gate, so the rescue
# never fires, and 0.92^32 only takes 855k nodes down to 59k -- the coarsening
# stall this constant used to cause. See coarsen.match_level.
_MULTILEVEL_MIN_SHRINK_RATIO = 0.6
_MULTILEVEL_COARSEST_ITERATIONS = 400
# The coarse rungs already solved global structure, so a fine level only has to
# relax locally. This is where multilevel gets its speed: 20 ticks at the finest
# level instead of the hundreds a flat layout would need.
_MULTILEVEL_REFINE_ITERATIONS = 20
_MULTILEVEL_REFINE_ALPHA = 0.25
_MULTILEVEL_REFINE_ALPHA_DECAY = 0.05
_MULTILEVEL_REFINE_DISTANCE_MAX = 400.0
# Barnes-Hut opening angle. d3 defaults to 0.9; the refinement rungs only need
# a local correction to an already-solved shape, and a wider angle is what
# keeps a 700k-node tick from costing ten seconds.
_MULTILEVEL_REFINE_THETA = 1.5
_MULTILEVEL_SIBLING_OFFSET = 15.0
_MULTILEVEL_BATCH_NODE_BUDGET = 120_000
_MULTILEVEL_BATCH_LINK_BUDGET = 200_000
_SMALL_COMPONENT_MIN_ITERATIONS = 60
_SMALL_COMPONENT_MAX_ITERATIONS = 400
_SMALL_COMPONENT_ITERATIONS_PER_DOUBLING = 30.0
# How many nodes one coordinate write-back statement carries. Set-based, but
# split so no single UPDATE has to move a million rows inside the per-statement
# cap on a small PostgreSQL.
_LAYOUT_WRITE_CHUNK_ROWS = 50_000
_LAYOUT_EDGE_READ_CHUNK_ROWS = 250_000


@dataclass(frozen=True)
class ProjectedGraphWindow:
    nodes: list[Any]
    edges: list[Any]
    type_counts: dict[str, int]
    relationship_type_counts: dict[str, int]
    mode: str
    max_nodes: int
    max_edges: int
    has_more_nodes: bool
    has_more_edges: bool
    center_entity_ids: tuple[uuid.UUID, ...] = ()
    hops: int | None = None
    center_missing: bool = False


def projection_cache_supported(
    *,
    entity_types: list[str] | None,
    relationship_types: list[str] | None,
    min_mention_count: int,
    property_filters: "Sequence[PropertyFilter] | None" = None,
) -> bool:
    """Return True when the persisted all-project projection matches request semantics."""

    return (
        not entity_types
        and not relationship_types
        and min_mention_count <= 1
        and not property_filters
    )


def coerce_optional_uuid(value: Any) -> uuid.UUID | None:
    if value in (None, ""):
        return None
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError):
        return None


__all__ = [
    "NETWORK_GRAPH_LAYOUT_ALGORITHM",
    "NETWORK_GRAPH_LAYOUT_NODE_ENGINE",
    "NETWORK_GRAPH_LAYOUT_PYTHON_ENGINE",
    "NETWORK_GRAPH_LOD_MAX_DEGREE",
    "NETWORK_GRAPH_RANKING_CONTRACT",
    "NETWORK_GRAPH_PROJECTION_ASSET_KEY",
    "NETWORK_GRAPH_PROJECTION_ENTITY_TYPES",
    "NETWORK_GRAPH_PROJECTION_EXCLUDED_ENTITY_TYPE_PREFIXES",
    "NETWORK_GRAPH_PROJECTION_EXCLUDED_ENTITY_TYPES",
    "NETWORK_GRAPH_PROJECTION_PARTITION_NAME",
    "ProjectedGraphWindow",
    "coerce_optional_uuid",
    "projection_cache_supported",
]
