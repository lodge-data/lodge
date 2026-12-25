"""Exact geographic totals over the caller's live aggregate admission."""

from sqlalchemy import text

from backend.core.network.projections.gated_counts import project_has_record_access
from backend.core.network.projections.geo_placement import _PLACEMENT_COUNTS_SQL
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.operation_gate import operation_admitted_sql
from backend.modules.permissions.data_access.record_admission import assert_governed


def visible_geo_placement_counts(session, projection):
    if not project_has_record_access(session, projection.project_id):
        return {
            "placed_nodes": int(projection.geo_node_count or 0),
            "unplaceable_nodes": int(projection.geo_unplaceable_count or 0),
        }
    assert_governed(session)
    admitted, params = operation_admitted_sql(
        kind=AssetKind.ENTITY,
        id_sql="node.entity_id",
        candidate_ids_sql="SELECT entity_id FROM network_graph_projection_nodes "
        "WHERE projection_id=:projection_id",
        operation="aggregate",
        prefix="placement_node",
    )
    row = session.execute(
        text(_PLACEMENT_COUNTS_SQL + " AND " + admitted),
        {
            "projection_id": projection.id,
            "project_id": projection.project_id,
            "tenant_id": projection.tenant_id,
            "project_branch_id": projection.project_branch_id,
            **params,
        },
    ).one()
    return {
        "placed_nodes": int(row.placed_node_count or 0),
        "unplaceable_nodes": int(row.unplaceable_node_count or 0),
    }
