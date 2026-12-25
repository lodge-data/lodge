"""Python approximation of d3-force, for hosts without the Node runtime.

This exists so local development and unit tests keep producing a physics
layout when Node or ``d3-force-3d`` is missing. It is an O(n^2) many-body
solver, so it refuses graphs the JS Barnes-Hut engine is required for rather
than quietly taking hours.
"""

from __future__ import annotations

import math

import numpy as np

from backend.core.network.projections.contracts import (
    _D3_CHARGE_CHUNK_SIZE,
    _D3_LINK_DISTANCE,
    _D3_MANY_BODY_STRENGTH,
    _D3_VELOCITY_DECAY,
    _GOLDEN_ANGLE,
    _PYTHON_D3_FORCE_LAYOUT_NODE_LIMIT,
)
from backend.core.network.projections.layout.force_payload import ForceGraph


class PythonForceUnavailable(RuntimeError):
    """The graph is too large for the Python approximation to be honest about."""


def python_force_batch(graphs: list[ForceGraph]) -> list[np.ndarray]:
    """Simulate every graph with the numpy approximation, in request order.

    The limit is on the batch total, not on its largest graph. Sixty
    two-thousand-node components each clear a per-graph gate and then cost
    sixty dense 2000x2000 many-body solves back to back, which is the runtime
    this gate exists to refuse.
    """

    total = sum(graph.node_count for graph in graphs)
    if total > _PYTHON_D3_FORCE_LAYOUT_NODE_LIMIT:
        raise PythonForceUnavailable(
            f"Node d3-force layout is required for {total} nodes across "
            f"{len(graphs)} simulation(s); the Python approximation is capped at "
            f"{_PYTHON_D3_FORCE_LAYOUT_NODE_LIMIT}"
        )
    return [_python_force_graph(graph) for graph in graphs]


def _python_force_graph(graph: ForceGraph) -> np.ndarray:
    positions = np.ascontiguousarray(graph.seeds, dtype=np.float64).copy()
    node_count = positions.shape[0]
    if node_count == 0 or graph.link_count == 0 or graph.iterations <= 0:
        return positions

    x = positions[:, 0]
    y = positions[:, 1]
    velocity_x = np.zeros(node_count, dtype=np.float64)
    velocity_y = np.zeros(node_count, dtype=np.float64)
    src = np.ascontiguousarray(graph.links[:, 0], dtype=np.int64)
    tgt = np.ascontiguousarray(graph.links[:, 1], dtype=np.int64)
    strengths, biases = _link_strengths(src, tgt, node_count=node_count)

    alpha = float(graph.alpha)
    for _ in range(int(graph.iterations)):
        alpha += (0.0 - alpha) * float(graph.alpha_decay)
        _apply_link_force(x, y, velocity_x, velocity_y, src, tgt, strengths, biases, alpha)
        _apply_many_body_force(x, y, velocity_x, velocity_y, alpha, graph.distance_max)
        x -= float(np.mean(x))
        y -= float(np.mean(y))
        velocity_x *= _D3_VELOCITY_DECAY
        velocity_y *= _D3_VELOCITY_DECAY
        x += velocity_x
        y += velocity_y
    return positions


def _link_strengths(
    src: np.ndarray,
    tgt: np.ndarray,
    *,
    node_count: int,
) -> tuple[np.ndarray, np.ndarray]:
    counts = np.zeros(node_count, dtype=np.float64)
    np.add.at(counts, src, 1.0)
    np.add.at(counts, tgt, 1.0)
    source_counts = counts[src]
    target_counts = counts[tgt]
    combined = source_counts + target_counts
    biases = np.divide(
        source_counts,
        combined,
        out=np.full_like(source_counts, 0.5),
        where=combined > 0,
    )
    min_counts = np.minimum(source_counts, target_counts)
    strengths = np.divide(1.0, min_counts, out=np.ones_like(min_counts), where=min_counts > 0)
    return strengths, biases


def _apply_link_force(
    x: np.ndarray,
    y: np.ndarray,
    velocity_x: np.ndarray,
    velocity_y: np.ndarray,
    src: np.ndarray,
    tgt: np.ndarray,
    strengths: np.ndarray,
    biases: np.ndarray,
    alpha: float,
) -> None:
    if len(src) == 0:
        return
    dx = x[tgt] + velocity_x[tgt] - x[src] - velocity_x[src]
    dy = y[tgt] + velocity_y[tgt] - y[src] - velocity_y[src]
    distance = np.hypot(dx, dy)
    coincident = distance <= 1e-12
    if np.any(coincident):
        offsets = np.nonzero(coincident)[0].astype(np.float64) + 1.0
        dx[coincident] = np.cos(offsets * _GOLDEN_ANGLE) * 1e-6
        dy[coincident] = np.sin(offsets * _GOLDEN_ANGLE) * 1e-6
        distance[coincident] = 1e-6

    factor = (distance - _D3_LINK_DISTANCE) / distance * alpha * strengths
    force_x = dx * factor
    force_y = dy * factor
    np.add.at(velocity_x, tgt, -force_x * biases)
    np.add.at(velocity_y, tgt, -force_y * biases)
    inverse_biases = 1.0 - biases
    np.add.at(velocity_x, src, force_x * inverse_biases)
    np.add.at(velocity_y, src, force_y * inverse_biases)


def _apply_many_body_force(
    x: np.ndarray,
    y: np.ndarray,
    velocity_x: np.ndarray,
    velocity_y: np.ndarray,
    alpha: float,
    distance_max: float,
) -> None:
    node_count = len(x)
    bounded = math.isfinite(distance_max) and distance_max > 0
    max_squared = distance_max * distance_max if bounded else math.inf
    for start in range(0, node_count, _D3_CHARGE_CHUNK_SIZE):
        end = min(start + _D3_CHARGE_CHUNK_SIZE, node_count)
        dx = x[np.newaxis, :] - x[start:end, np.newaxis]
        dy = y[np.newaxis, :] - y[start:end, np.newaxis]
        distance_squared = dx * dx + dy * dy
        rows = np.arange(end - start)
        distance_squared[rows, np.arange(start, end)] = np.inf

        coincident = np.isfinite(distance_squared) & (distance_squared <= 1e-18)
        if np.any(coincident):
            row_indices, column_indices = np.nonzero(coincident)
            seeds = (start + row_indices + 1).astype(np.float64) * (column_indices + 1)
            dx[row_indices, column_indices] = np.cos(seeds * _GOLDEN_ANGLE) * 1e-6
            dy[row_indices, column_indices] = np.sin(seeds * _GOLDEN_ANGLE) * 1e-6
            distance_squared[row_indices, column_indices] = 1e-12

        denominator = np.where(
            distance_squared < 1.0,
            np.sqrt(distance_squared),
            distance_squared,
        )
        coefficient = _D3_MANY_BODY_STRENGTH * alpha / denominator
        coefficient[~np.isfinite(coefficient)] = 0.0
        if max_squared != math.inf:
            coefficient[distance_squared > max_squared] = 0.0
        velocity_x[start:end] += np.sum(dx * coefficient, axis=1)
        velocity_y[start:end] += np.sum(dy * coefficient, axis=1)


__all__ = ["PythonForceUnavailable", "python_force_batch"]
