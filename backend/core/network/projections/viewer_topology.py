"""Stream the projection topology admitted for one caller and operation."""

from sqlalchemy import text

from backend.core.ontology.relationship_access_sql import network_relationship_access_sql
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.operation_gate import operation_admitted_sql


def viewer_topology(session, projection, operation, *, limits=None, include_types=False):
    nodes, node_params = operation_admitted_sql(
        kind=AssetKind.ENTITY,
        id_sql="node.entity_id",
        candidate_ids_sql="SELECT entity_id FROM network_graph_projection_nodes "
        "WHERE projection_id=:projection_id",
        operation=operation,
        prefix="viewer_node",
    )
    edges, edge_params = operation_admitted_sql(
        kind=AssetKind.RELATIONSHIP,
        id_sql="edge.relationship_id",
        candidate_ids_sql="SELECT relationship_id FROM network_graph_projection_edges "
        "WHERE projection_id=:projection_id",
        operation=operation,
        prefix="viewer_edge",
    )
    node_columns = "node.entity_id,e.entity_type" if include_types else "node.entity_id"
    edge_columns = "edge.from_entity_id,edge.to_entity_id"
    if include_types:
        edge_columns += ",edge.relationship_type"
    node_sql = (
        f"SELECT {node_columns} FROM network_graph_projection_nodes node "
        "JOIN entities e ON e.id=node.entity_id WHERE node.projection_id=:projection_id "
        f"AND e.archived_at IS NULL AND {nodes}"
    )
    if limits is not None:
        node_sql += f" LIMIT {int(limits[0])}"
    relationships = network_relationship_access_sql(projection_scope=True, bounded_ids=False)
    edge_sql = f"""
        WITH admitted_nodes AS MATERIALIZED ({node_sql}),
             readable_edges AS ({relationships})
        SELECT {edge_columns} FROM network_graph_projection_edges edge
        JOIN admitted_nodes source ON source.entity_id=edge.from_entity_id
        JOIN admitted_nodes target ON target.entity_id=edge.to_entity_id
        JOIN readable_edges relationship ON relationship.id=edge.relationship_id
        WHERE edge.projection_id=:projection_id AND {edges}
    """
    if limits is not None:
        edge_sql += f" LIMIT {int(limits[1])}"
    params = {
        "project_id": projection.project_id,
        "projection_id": projection.id,
        **node_params,
        **edge_params,
    }
    options = {"stream_results": True, "yield_per": 5000}
    node_rows = session.execute(text(node_sql), params, execution_options=options)
    if not include_types:
        node_rows = node_rows.scalars()
    edge_rows = session.execute(text(edge_sql), params, execution_options=options)
    return node_rows, edge_rows
