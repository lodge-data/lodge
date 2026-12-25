"""Solve one connected component with a multilevel force-directed layout."""

from __future__ import annotations

import logging
import math
import time
from dataclasses import dataclass, field

import numpy as np

from backend.core.network.projections.contracts import (
    _D3_ALPHA_DECAY,
    _D3_MAX_LINK_MULTIPLICITY,
    _GOLDEN_ANGLE,
    _MULTILEVEL_COARSEST_ITERATIONS,
    _MULTILEVEL_COARSEST_NODE_LIMIT,
    _MULTILEVEL_MATCHING_ROUNDS,
    _MULTILEVEL_MAX_LEVELS,
    _MULTILEVEL_MIN_SHRINK_RATIO,
    _MULTILEVEL_REFINE_ALPHA,
    _MULTILEVEL_REFINE_ALPHA_DECAY,
    _MULTILEVEL_REFINE_DISTANCE_MAX,
    _MULTILEVEL_REFINE_ITERATIONS,
    _MULTILEVEL_REFINE_THETA,
    _MULTILEVEL_SIBLING_OFFSET,
)
from backend.core.network.projections.layout.force import phyllotaxis_seeds, run_force_batch
from backend.core.network.projections.layout.force_payload import ForceGraph
from backend.core.network.projections.layout.multilevel.coarsen import (
    CoarseLevel,
    build_hierarchy,
)
from backend.modules.asset_graph.runtime.deadline import graph_sql_stage

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class LevelTiming:
    """What one rung of the hierarchy cost, for the run's telemetry."""

    nodes: int
    links: int
    iterations: int
    seconds: float
    engine: str

    def describe(self) -> str:
        """One rung as a line an operator can read in the run report."""

        return f"{self.nodes}n/{self.links}l/{self.iterations}i/{self.seconds:.2f}s"


@dataclass
class MultilevelTelemetry:
    """Per-component evidence that the layout actually ran the physics."""

    levels: list[LevelTiming] = field(default_factory=list)

    def record(
        self,
        *,
        nodes: int,
        links: int,
        iterations: int,
        seconds: float,
        engine: str,
    ) -> None:
        self.levels.append(
            LevelTiming(
                nodes=nodes,
                links=links,
                iterations=iterations,
                seconds=seconds,
                engine=engine,
            )
        )

    @property
    def level_count(self) -> int:
        return len(self.levels)

    @property
    def total_seconds(self) -> float:
        return sum(level.seconds for level in self.levels)


def multilevel_component_positions(
    node_count: int,
    pairs: np.ndarray,
    weights: np.ndarray,
    *,
    telemetry: MultilevelTelemetry | None = None,
) -> np.ndarray:
    """Lay one component out by solving it small and interpolating back down."""

    if node_count <= 0:
        return np.zeros((0, 2), dtype=np.float64)
    if node_count == 1 or pairs.shape[0] == 0:
        return np.zeros((node_count, 2), dtype=np.float64)

    hierarchy = build_hierarchy(
        node_count,
        pairs,
        weights,
        coarsest_node_limit=_MULTILEVEL_COARSEST_NODE_LIMIT,
        max_levels=_MULTILEVEL_MAX_LEVELS,
        matching_rounds=_MULTILEVEL_MATCHING_ROUNDS,
        min_shrink_ratio=_MULTILEVEL_MIN_SHRINK_RATIO,
    )
    with graph_sql_stage("layout_force_coarsest"):
        positions = _run_level(
            node_count=hierarchy.coarsest_node_count,
            pairs=hierarchy.coarsest_links,
            weights=hierarchy.coarsest_weights,
            seeds=phyllotaxis_seeds(hierarchy.coarsest_node_count),
            iterations=_MULTILEVEL_COARSEST_ITERATIONS,
            alpha=1.0,
            alpha_decay=_D3_ALPHA_DECAY,
            distance_max=0.0,
            theta=0.0,
            telemetry=telemetry,
        )
    for level in reversed(hierarchy.levels):
        with graph_sql_stage("layout_force_refine"):
            positions = _run_level(
                node_count=level.fine_node_count,
                pairs=level.fine_links,
                weights=level.fine_weights,
                seeds=interpolate(positions, level),
                iterations=_MULTILEVEL_REFINE_ITERATIONS,
                alpha=_MULTILEVEL_REFINE_ALPHA,
                alpha_decay=_MULTILEVEL_REFINE_ALPHA_DECAY,
                # Global shape is already settled by the coarser rungs, so the
                # fine levels only need short-range repulsion. Bounding it is
                # what keeps a 900k-node tick affordable in Barnes-Hut.
                distance_max=_MULTILEVEL_REFINE_DISTANCE_MAX,
                theta=_MULTILEVEL_REFINE_THETA,
                telemetry=telemetry,
            )
    return positions


def interpolate(coarse_positions: np.ndarray, level: CoarseLevel) -> np.ndarray:
    """Seed every fine node from its supernode, spread siblings, keep density.

    Expanding by ``sqrt(fine / coarse)`` holds nodes-per-area constant as the
    graph doubles, so the refinement pass starts at working scale instead of
    having to blow a collapsed blob back open.
    """

    seeds = coarse_positions[level.mapping]
    coarse_count = max(level.coarse_node_count, 1)
    seeds = seeds * math.sqrt(level.fine_node_count / coarse_count)
    rank = _sibling_rank(level.mapping, level.coarse_node_count)
    spread = np.nonzero(rank > 0)[0]
    if spread.size:
        angle = spread.astype(np.float64) * _GOLDEN_ANGLE
        radius = _MULTILEVEL_SIBLING_OFFSET * np.sqrt(rank[spread].astype(np.float64))
        seeds[spread, 0] += radius * np.cos(angle)
        seeds[spread, 1] += radius * np.sin(angle)
    return seeds


def level_force_graph(
    *,
    node_count: int,
    pairs: np.ndarray,
    weights: np.ndarray,
    seeds: np.ndarray,
    iterations: int,
    alpha: float,
    alpha_decay: float,
    distance_max: float,
    theta: float = 0.0,
) -> ForceGraph:
    """Turn one level into a request the shared force engine understands."""

    return ForceGraph(
        seeds=seeds,
        links=weighted_links(pairs, weights),
        iterations=iterations,
        alpha=alpha,
        alpha_decay=alpha_decay,
        distance_max=distance_max,
        theta=theta,
    )


def weighted_links(pairs: np.ndarray, weights: np.ndarray) -> np.ndarray:
    """Repeat each edge by its d3 multiplicity so weight becomes link strength.

    d3's link force has no weight input; the renderer has always expressed a
    heavier edge as several unit links. Contraction concentrates weight fast,
    so the repeat count is sqrt-damped and capped -- otherwise one coarse edge
    standing for 40k fine edges would drag its whole level into a point.
    """

    if pairs.shape[0] == 0:
        return np.zeros((0, 2), dtype=np.int32)
    counts = np.clip(
        np.rint(np.sqrt(np.maximum(weights, 1.0))).astype(np.int64),
        1,
        _D3_MAX_LINK_MULTIPLICITY,
    )
    if bool(np.all(counts == 1)):
        return np.ascontiguousarray(pairs, dtype=np.int32)
    return np.ascontiguousarray(np.repeat(pairs, counts, axis=0), dtype=np.int32)


def _run_level(
    *,
    node_count: int,
    pairs: np.ndarray,
    weights: np.ndarray,
    seeds: np.ndarray,
    iterations: int,
    alpha: float,
    alpha_decay: float,
    distance_max: float,
    theta: float,
    telemetry: MultilevelTelemetry | None,
) -> np.ndarray:
    request = level_force_graph(
        node_count=node_count,
        pairs=pairs,
        weights=weights,
        seeds=seeds,
        iterations=iterations,
        alpha=alpha,
        alpha_decay=alpha_decay,
        distance_max=distance_max,
        theta=theta,
    )
    started = time.perf_counter()
    result = run_force_batch([request])
    positions = result.positions[0]
    elapsed = time.perf_counter() - started
    if telemetry is not None:
        telemetry.record(
            nodes=node_count,
            links=request.link_count,
            iterations=iterations,
            seconds=round(elapsed, 3),
            engine=result.engine,
        )
    logger.debug(
        "multilevel layout level: %d nodes / %d links / %d iterations in %.2fs",
        node_count,
        request.link_count,
        iterations,
        elapsed,
    )
    return positions


def _sibling_rank(mapping: np.ndarray, coarse_node_count: int) -> np.ndarray:
    """Position of each fine node inside its supernode, in fine-index order."""

    order = np.argsort(mapping, kind="stable")
    grouped = mapping[order]
    starts = np.searchsorted(grouped, np.arange(coarse_node_count, dtype=mapping.dtype))
    ranks = np.empty(mapping.shape[0], dtype=np.int64)
    ranks[order] = np.arange(mapping.shape[0], dtype=np.int64) - starts[grouped]
    return ranks


__all__ = [
    "LevelTiming",
    "MultilevelTelemetry",
    "interpolate",
    "level_force_graph",
    "multilevel_component_positions",
    "weighted_links",
]
