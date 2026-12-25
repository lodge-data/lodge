"""Area-weighted packing of independent clusters onto one canvas."""

from __future__ import annotations

import math
from collections.abc import Sequence

from backend.core.network.projections.contracts import (
    _COMMUNITY_CLUSTER_MIN_RADIUS,
    _COMMUNITY_CLUSTER_RADIUS_PER_SQRT_NODE,
    _GOLDEN_ANGLE,
)


def cluster_radius(member_count: int) -> float:
    """The canvas radius one cluster of this size is entitled to."""

    return max(
        _COMMUNITY_CLUSTER_MIN_RADIUS,
        math.sqrt(max(member_count, 1)) * _COMMUNITY_CLUSTER_RADIUS_PER_SQRT_NODE,
    )


def sunflower_centers(sizes: Sequence[int]) -> list[tuple[float, float]]:
    """Place clusters, largest first, so their footprints do not overlap.

    A single ring only works for a handful of clusters; with thousands (the
    shape of a real corpus, one giant component plus a long tail) a ring puts
    every hub on one circle and the large clusters overlap into an arc. Pushing
    each successive centre out by the cumulative footprint keeps the largest
    structure central and dusts the small ones outward.
    """

    if not sizes:
        return []
    centers: list[tuple[float, float]] = [(0.0, 0.0)]
    cumulative_area = (2.0 * cluster_radius(int(sizes[0]))) ** 2
    for index in range(1, len(sizes)):
        footprint = 2.0 * cluster_radius(int(sizes[index]))
        cumulative_area += footprint * footprint
        radius = math.sqrt(cumulative_area / math.pi)
        angle = index * _GOLDEN_ANGLE
        centers.append((round(radius * math.cos(angle), 3), round(radius * math.sin(angle), 3)))
    return centers


__all__ = ["cluster_radius", "sunflower_centers"]
