"""Decide, and run, the layout stage for one projection generation."""

from __future__ import annotations

import logging
from collections.abc import Callable

from sqlmodel import Session

from backend.core.network.projections.layout.force import expected_layout_engine
from backend.core.network.projections.layout.materialize import apply_stable_layout
from backend.core.network.projections.layout.signature import (
    layout_signature,
    layout_topology_digest,
)
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection

logger = logging.getLogger(__name__)

LayoutStats = dict[str, float | int | str]


def unchanged_layout_stats() -> LayoutStats:
    """Stats for a generation whose rows were reused wholesale."""
    return {"layout_sec": 0.0, "layout_nodes": 0, "layout_skipped": 1}


def run_layout_stage(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    node_count: int,
    affected_only: bool,
    previous_layout_signature: str | None,
    progress_callback: Callable[..., None] | None = None,
) -> LayoutStats:
    """Lay the projection out, or keep the coordinates a re-layout would reproduce.

    The layout is a pure function of the node id set and the endpoint pairs, so
    a generation whose fingerprint matches the last laid-out one would recompute
    the coordinates already stored. Relationship churn that re-observes existing
    pairs moves the graph signature (rows are rebuilt) without moving one
    endpoint, which is exactly the shape that pushed a 919k-node project past
    its run budget in the ``layout`` stage. Skipping there costs one aggregate
    scan and keeps every coordinate.
    """

    digest = layout_topology_digest(session, projection_id=projection.id)
    expected_engine = expected_layout_engine()
    expected_signature = layout_signature(digest, engine=expected_engine)
    if previous_layout_signature is not None and previous_layout_signature == expected_signature:
        logger.info(
            "network projection %s reused layout: topology fingerprint unchanged",
            projection.id,
        )
        stats: LayoutStats = {
            "layout_sec": 0.0,
            "layout_nodes": 0,
            "layout_skipped": 1,
            "layout_reused_topology": 1,
        }
        if affected_only:
            stats["layout_incremental"] = 1
        stats["layout_signature"] = expected_signature
        return stats

    if progress_callback is not None:
        progress_callback("layout", items=0, total=node_count)
    stats = _apply_stable_layout(
        session,
        projection=projection,
        affected_only=affected_only,
    )
    if progress_callback is not None:
        progress_callback("layout", items=node_count, total=node_count, force=True)
    if affected_only:
        stats["layout_incremental"] = 1
    # Stamp the engine that actually ran, not the one this host expected: a Node
    # engine that died mid-run leaves approximation coordinates behind, and the
    # next generation has to see them as stale.
    stats["layout_signature"] = layout_signature(
        digest, engine=str(stats.get("layout_engine") or "") or expected_engine
    )
    return stats


def _apply_stable_layout(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    affected_only: bool = False,
) -> LayoutStats:
    """Seam the tests replace to exercise a failing layout stage."""

    return apply_stable_layout(session, projection=projection, affected_only=affected_only)


__all__ = ["LayoutStats", "run_layout_stage", "unchanged_layout_stats"]
