"""Entry point to the d3-force engine used by every graph projection layout."""

from __future__ import annotations

import logging
from dataclasses import dataclass

import numpy as np

from backend.core.network.projections.contracts import (
    _D3_INITIAL_RADIUS,
    _GOLDEN_ANGLE,
    NETWORK_GRAPH_LAYOUT_NODE_ENGINE,
    NETWORK_GRAPH_LAYOUT_PYTHON_ENGINE,
)
from backend.core.network.projections.layout.force_node import (
    node_force_available,
    node_force_batch,
)
from backend.core.network.projections.layout.force_payload import ForceGraph
from backend.core.network.projections.layout.force_python import python_force_batch

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ForceResult:
    """Coordinates, plus which solver actually produced them.

    The engine travels with the positions because it is not an implementation
    detail: the two solvers do not agree to the pixel, so the run report has to
    say which one ran and the layout signature has to hash it.
    """

    positions: list[np.ndarray]
    engine: str


def run_force_batch(graphs: list[ForceGraph]) -> ForceResult:
    """Simulate independent graphs, preferring the pinned Node ``d3-force-3d``.

    Raises when neither engine can run the batch. There is deliberately no
    physics-free placement behind this: scattering a million nodes on a spiral
    and calling it a layout is the behaviour this module replaced, and a run
    that cannot do the physics should fail where an operator can see it rather
    than publish an uninterpretable map.
    """

    positions = node_force_batch(graphs)
    if positions is not None:
        return ForceResult(positions=positions, engine=NETWORK_GRAPH_LAYOUT_NODE_ENGINE)
    logger.warning(
        "Falling back to the Python d3-force approximation for %d graphs / %d nodes",
        len(graphs),
        sum(graph.node_count for graph in graphs),
    )
    return ForceResult(
        positions=python_force_batch(graphs),
        engine=NETWORK_GRAPH_LAYOUT_PYTHON_ENGINE,
    )


def expected_layout_engine() -> str:
    """The engine this host will reach for, before any batch has run.

    Used to decide whether stored coordinates are still the ones a re-layout
    would produce. It is the expectation, not the outcome: a Node engine that
    crashes mid-run still stamps the fallback's identity on what it wrote.
    """

    return (
        NETWORK_GRAPH_LAYOUT_NODE_ENGINE
        if node_force_available()
        else NETWORK_GRAPH_LAYOUT_PYTHON_ENGINE
    )


def phyllotaxis_seeds(node_count: int, *, radius: float = _D3_INITIAL_RADIUS) -> np.ndarray:
    """d3's own default node placement: a deterministic sunflower spiral."""

    if node_count <= 0:
        return np.zeros((0, 2), dtype=np.float64)
    index = np.arange(node_count, dtype=np.float64)
    distance = radius * np.sqrt(0.5 + index)
    angle = index * _GOLDEN_ANGLE
    seeds = np.empty((node_count, 2), dtype=np.float64)
    seeds[:, 0] = distance * np.cos(angle)
    seeds[:, 1] = distance * np.sin(angle)
    return seeds


__all__ = [
    "ForceResult",
    "expected_layout_engine",
    "phyllotaxis_seeds",
    "run_force_batch",
]
