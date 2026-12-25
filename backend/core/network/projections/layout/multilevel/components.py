"""Lay every connected component out on its own, then pack them onto one canvas.

Component-at-a-time is what makes a million-node layout tractable and correct at
once: the working set is bounded by the largest component, the components are
independent, and packing them by footprint is what keeps unrelated structure
visibly separate instead of smeared through one blob.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

from backend.core.network.projections.contracts import (
    _D3_ALPHA_DECAY,
    _MULTILEVEL_BATCH_LINK_BUDGET,
    _MULTILEVEL_BATCH_NODE_BUDGET,
    _MULTILEVEL_COARSEST_NODE_LIMIT,
    _SMALL_COMPONENT_ITERATIONS_PER_DOUBLING,
    _SMALL_COMPONENT_MAX_ITERATIONS,
    _SMALL_COMPONENT_MIN_ITERATIONS,
)
from backend.core.network.projections.layout.force import phyllotaxis_seeds, run_force_batch
from backend.core.network.projections.layout.multilevel.coarsen import canonical_edges
from backend.core.network.projections.layout.multilevel.engine import (
    LevelTiming,
    MultilevelTelemetry,
    level_force_graph,
    multilevel_component_positions,
)
from backend.core.network.projections.layout.packing import cluster_radius, sunflower_centers
from backend.modules.asset_graph.runtime.deadline import graph_sql_stage


@dataclass
class Component:
    """One connected component in its own dense 0..n-1 index space."""

    nodes: np.ndarray
    pairs: np.ndarray
    weights: np.ndarray

    @property
    def size(self) -> int:
        return int(self.nodes.shape[0])


@dataclass
class GraphLayoutStats:
    """What the layout did, in numbers a run report can carry."""

    node_count: int = 0
    edge_count: int = 0
    component_count: int = 0
    largest_component: int = 0
    multilevel_components: int = 0
    batched_components: int = 0
    force_batches: int = 0
    level_count: int = 0
    force_seconds: float = 0.0
    levels: list[LevelTiming] = field(default_factory=list)
    engines: list[str] = field(default_factory=list)

    def record_engine(self, engine: str) -> None:
        """Remember every solver that ran, in first-use order."""

        if engine not in self.engines:
            self.engines.append(engine)


def layout_graph_positions(
    node_count: int,
    links: np.ndarray,
    *,
    stats: GraphLayoutStats | None = None,
) -> np.ndarray:
    """Compute physics coordinates for every node, packed component by component."""

    positions = np.zeros((node_count, 2), dtype=np.float64)
    if node_count == 0:
        return positions
    with graph_sql_stage("layout_components"):
        pairs, weights = canonical_edges(node_count, links)
        components = split_components(node_count, pairs, weights)
    if stats is not None:
        stats.node_count = node_count
        stats.edge_count = int(pairs.shape[0])
        stats.component_count = len(components)
        stats.largest_component = max((component.size for component in components), default=0)

    # Every slot starts as a real array, so an unfilled component places its
    # nodes on its own centre rather than needing an is-None branch downstream
    # that nothing can reach.
    local_positions: list[np.ndarray] = [
        np.zeros((component.size, 2), dtype=np.float64) for component in components
    ]
    small: list[int] = []
    for index, component in enumerate(components):
        if component.size <= 1:
            continue
        if component.size > _MULTILEVEL_COARSEST_NODE_LIMIT:
            telemetry = MultilevelTelemetry()
            local_positions[index] = multilevel_component_positions(
                component.size, component.pairs, component.weights, telemetry=telemetry
            )
            if stats is not None:
                stats.multilevel_components += 1
                stats.level_count += telemetry.level_count
                stats.force_seconds += telemetry.total_seconds
                stats.levels.extend(telemetry.levels)
                for level in telemetry.levels:
                    stats.record_engine(level.engine)
        else:
            small.append(index)

    _layout_small_components(components, small, local_positions, stats)
    _assemble(components, local_positions, positions)
    return positions


def split_components(
    node_count: int,
    pairs: np.ndarray,
    weights: np.ndarray,
) -> list[Component]:
    """Split into components ordered largest first, ties by lowest node index."""

    labels = _component_labels(node_count, pairs)
    order = np.argsort(labels, kind="stable")
    grouped = labels[order]
    label_count = int(labels.max()) + 1 if node_count else 0
    starts = np.searchsorted(grouped, np.arange(label_count, dtype=labels.dtype))
    sizes = np.bincount(labels, minlength=label_count)
    # Nodes carry their global index in ascending order inside each group
    # (stable argsort), so ``starts`` also gives each component's lowest index.
    ranking = np.lexsort((order[starts], -sizes))

    local_index = np.empty(node_count, dtype=np.int64)
    local_index[order] = np.arange(node_count, dtype=np.int64) - starts[grouped]
    slot = np.empty(label_count, dtype=np.int64)
    slot[ranking] = np.arange(label_count, dtype=np.int64)

    edge_slot = slot[labels[pairs[:, 0]]] if pairs.shape[0] else np.zeros(0, dtype=np.int64)
    edge_order = np.argsort(edge_slot, kind="stable")
    edge_starts = np.searchsorted(edge_slot[edge_order], np.arange(label_count + 1))

    components: list[Component] = []
    for position, label in enumerate(ranking):
        start = int(starts[label])
        stop = start + int(sizes[label])
        member_edges = edge_order[int(edge_starts[position]) : int(edge_starts[position + 1])]
        component_pairs = (
            local_index[pairs[member_edges]].astype(np.int32)
            if member_edges.size
            else np.zeros((0, 2), dtype=np.int32)
        )
        components.append(
            Component(
                nodes=order[start:stop],
                pairs=component_pairs,
                weights=weights[member_edges],
            )
        )
    return components


def _component_labels(node_count: int, pairs: np.ndarray) -> np.ndarray:
    if node_count == 0:
        return np.zeros(0, dtype=np.int64)
    if pairs.shape[0] == 0:
        return np.arange(node_count, dtype=np.int64)
    data = np.ones(pairs.shape[0], dtype=np.int8)
    adjacency = coo_matrix(
        (data, (pairs[:, 0], pairs[:, 1])),
        shape=(node_count, node_count),
    ).tocsr()
    _count, labels = connected_components(adjacency, directed=False, return_labels=True)
    return labels.astype(np.int64, copy=False)


def _layout_small_components(
    components: list[Component],
    small: list[int],
    local_positions: list[np.ndarray],
    stats: GraphLayoutStats | None,
) -> None:
    """Run every small component through the engine, many per Node process.

    A corpus-scale graph has tens of thousands of small components. One
    subprocess each would cost more in process startup than in physics, so they
    are batched; each still gets its own independent simulation.
    """

    batch: list[int] = []
    batch_nodes = 0
    batch_links = 0
    for index in small:
        component = components[index]
        if batch and (
            batch_nodes + component.size > _MULTILEVEL_BATCH_NODE_BUDGET
            or batch_links + component.pairs.shape[0] > _MULTILEVEL_BATCH_LINK_BUDGET
        ):
            _run_small_batch(components, batch, local_positions, stats)
            batch, batch_nodes, batch_links = [], 0, 0
        batch.append(index)
        batch_nodes += component.size
        batch_links += int(component.pairs.shape[0])
    if batch:
        _run_small_batch(components, batch, local_positions, stats)


def _run_small_batch(
    components: list[Component],
    batch: list[int],
    local_positions: list[np.ndarray],
    stats: GraphLayoutStats | None,
) -> None:
    requests = [
        level_force_graph(
            node_count=components[index].size,
            pairs=components[index].pairs,
            weights=components[index].weights,
            seeds=phyllotaxis_seeds(components[index].size),
            iterations=small_component_iterations(components[index].size),
            alpha=1.0,
            alpha_decay=_D3_ALPHA_DECAY,
            distance_max=0.0,
        )
        for index in batch
    ]
    started = time.perf_counter()
    with graph_sql_stage("layout_force_small_components"):
        result = run_force_batch(requests)
    elapsed = time.perf_counter() - started
    for index, coordinates in zip(batch, result.positions, strict=True):
        local_positions[index] = coordinates
    if stats is None:
        return
    stats.force_batches += 1
    stats.batched_components += len(batch)
    stats.force_seconds += elapsed
    stats.record_engine(result.engine)
    stats.levels.append(
        LevelTiming(
            nodes=sum(request.node_count for request in requests),
            links=sum(request.link_count for request in requests),
            iterations=max(request.iterations for request in requests),
            seconds=round(elapsed, 3),
            engine=result.engine,
        )
    )


def small_component_iterations(size: int) -> int:
    """Enough ticks for a small component to settle, and no more.

    Iteration count is what a batch of tens of thousands of components costs, so
    it scales with the component instead of paying the whole-graph budget for a
    triangle.
    """

    if size <= 1:
        return 0
    scaled = _SMALL_COMPONENT_MIN_ITERATIONS + _SMALL_COMPONENT_ITERATIONS_PER_DOUBLING * math.log2(
        size
    )
    return int(min(_SMALL_COMPONENT_MAX_ITERATIONS, round(scaled)))


def _assemble(
    components: list[Component],
    local_positions: list[np.ndarray],
    positions: np.ndarray,
) -> None:
    centers = sunflower_centers([component.size for component in components])
    for component, coordinates, (center_x, center_y) in zip(
        components, local_positions, centers, strict=True
    ):
        if coordinates.shape[0] == 0:
            continue
        scaled = _normalize(coordinates, cluster_radius(component.size))
        positions[component.nodes, 0] = np.round(scaled[:, 0] + center_x, 3)
        positions[component.nodes, 1] = np.round(scaled[:, 1] + center_y, 3)


def _normalize(coordinates: np.ndarray, target_radius: float) -> np.ndarray:
    """Recentre a component on the origin and scale it to its packed footprint."""

    finite = np.isfinite(coordinates)
    if not bool(np.all(finite)):
        coordinates = np.where(finite, coordinates, 0.0)
    centered = coordinates - coordinates.mean(axis=0)
    max_radius = float(np.max(np.hypot(centered[:, 0], centered[:, 1])))
    if not math.isfinite(max_radius) or max_radius <= 1e-9:
        return centered
    return centered * (target_radius / max_radius)


__all__ = [
    "Component",
    "GraphLayoutStats",
    "layout_graph_positions",
    "small_component_iterations",
    "split_components",
]
