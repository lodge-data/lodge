"""Apply the multilevel physics layout to one projection generation.

Every projected graph takes this path, at every size. There is no second,
cheaper placement to fall into: a rank spiral with a couple of smoothing passes
is not a layout, and shipping one for the largest and most important graphs was
exactly backwards. Size is handled by coarsening the graph until the physics is
affordable, not by giving up on the physics.
"""

from __future__ import annotations

import time

from sqlalchemy import text
from sqlmodel import Session

from backend.core.network.projections.layout.multilevel.components import (
    GraphLayoutStats,
    layout_graph_positions,
)
from backend.core.network.projections.layout.scale_sql import (
    prepare_layout_node_index,
    read_layout_edges,
    write_layout_positions,
)
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection
from backend.modules.asset_graph.runtime.deadline import graph_sql_stage

LAYOUT_MODE = "multilevel_force"
# How many rungs of level evidence the run report carries. A 900k-node graph
# with tens of thousands of small components produces far more entries than a
# metadata field should hold; the head is where the expensive levels are.
_LEVEL_EVIDENCE_LIMIT = 12


def apply_stable_layout(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    affected_only: bool = False,
) -> dict[str, float | int | str]:
    """Lay the whole projection out and write the coordinates back in bulk.

    ``affected_only`` marks an incremental generation. It cannot narrow the
    computation -- a force layout is a global solution, and placing a changed
    node against neighbours from a different solution tears the map -- so it
    only lets a generation with nothing affected skip the work entirely. The
    stage above this one already skips whenever the topology fingerprint is
    unchanged, which is what keeps churn off this path.
    """

    started = time.perf_counter()
    if affected_only and not _has_affected_entities(session):
        return _stats(started, stats=GraphLayoutStats(), updated=0, skipped=True)

    node_count = prepare_layout_node_index(session, projection_id=projection.id)
    if node_count == 0:
        return _stats(started, stats=GraphLayoutStats(), updated=0)
    edges = read_layout_edges(session, projection_id=projection.id)
    stats = GraphLayoutStats()
    positions = layout_graph_positions(node_count, edges, stats=stats)
    del edges
    updated = write_layout_positions(session, projection_id=projection.id, positions=positions)
    return _stats(started, stats=stats, updated=updated)


def _has_affected_entities(session: Session) -> bool:
    with graph_sql_stage("layout_affected_probe"):
        return bool(
            session.execute(
                text("SELECT EXISTS (SELECT 1 FROM network_graph_projection_affected_entities)")
            ).scalar()
        )


def _stats(
    started: float,
    *,
    stats: GraphLayoutStats,
    updated: int,
    skipped: bool = False,
) -> dict[str, float | int | str]:
    report: dict[str, float | int | str] = {
        "layout_sec": round(time.perf_counter() - started, 3),
        "layout_nodes": stats.node_count,
        "layout_updated_nodes": updated,
        "layout_mode": LAYOUT_MODE,
        "layout_edges": stats.edge_count,
        "layout_components": stats.component_count,
        "layout_largest_component": stats.largest_component,
        "layout_multilevel_components": stats.multilevel_components,
        "layout_batched_components": stats.batched_components,
        "layout_force_batches": stats.force_batches,
        "layout_levels": stats.level_count,
        "layout_force_sec": round(stats.force_seconds, 3),
        "layout_engine": "+".join(stats.engines),
        "layout_level_evidence": _level_evidence(stats),
    }
    if skipped:
        report["layout_skipped"] = 1
    return report


def _level_evidence(stats: GraphLayoutStats) -> str:
    """Prove the physics ran, per rung, in one bounded operator-readable field.

    Without it a run report says only how long the layout took, which is the
    same shape a placement that skipped the physics entirely would produce.
    """

    shown = [level.describe() for level in stats.levels[:_LEVEL_EVIDENCE_LIMIT]]
    remainder = len(stats.levels) - len(shown)
    if remainder > 0:
        shown.append(f"+{remainder} more")
    return "; ".join(shown)


__all__ = ["LAYOUT_MODE", "apply_stable_layout"]
