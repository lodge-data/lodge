"""Stable fingerprint of the inputs the graph layout actually reads."""

from __future__ import annotations

import hashlib
import uuid

from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlmodel import Session

from backend.core.network.projections.contracts import NETWORK_GRAPH_LAYOUT_ALGORITHM
from backend.modules.asset_graph.runtime.deadline import graph_sql_stage

# Two independently seeded order-independent sums per relation. The layout is a
# pure function of the node id set and the directed endpoint multiset, so a
# matching fingerprint means a full re-layout would reproduce the coordinates
# already stored. Sums are aggregated in one sequential scan per relation, which
# is orders of magnitude cheaper than the layout it lets us skip.
_LAYOUT_SIGNATURE_SQL = text(
    """
    SELECT
        nodes.row_count AS node_count,
        nodes.hash_a AS node_hash_a,
        nodes.hash_b AS node_hash_b,
        edges.row_count AS edge_count,
        edges.hash_a AS edge_hash_a,
        edges.hash_b AS edge_hash_b
    FROM (
        SELECT
            count(*)::bigint AS row_count,
            COALESCE(sum(hashtextextended(entity_id::text, 8191)::numeric), 0) AS hash_a,
            COALESCE(sum(hashtextextended(entity_id::text, 65521)::numeric), 0) AS hash_b
        FROM network_graph_projection_nodes
        WHERE projection_id = :projection_id
    ) nodes
    CROSS JOIN (
        SELECT
            count(*)::bigint AS row_count,
            COALESCE(
                sum(
                    hashtextextended(
                        from_entity_id::text || '>' || to_entity_id::text, 8191
                    )::numeric
                ),
                0
            ) AS hash_a,
            COALESCE(
                sum(
                    hashtextextended(
                        from_entity_id::text || '>' || to_entity_id::text, 65521
                    )::numeric
                ),
                0
            ) AS hash_b
        FROM network_graph_projection_edges
        WHERE projection_id = :projection_id
    ) edges
    """
).bindparams(bindparam("projection_id", type_=PG_UUID(as_uuid=True)))


def layout_topology_digest(session: Session, *, projection_id: uuid.UUID) -> str:
    """Fingerprint the node ids and endpoint pairs this projection lays out."""

    with graph_sql_stage("layout_signature"):
        row = session.execute(_LAYOUT_SIGNATURE_SQL, {"projection_id": projection_id}).one()
    payload = "|".join(
        (
            str(int(row.node_count or 0)),
            str(row.node_hash_a),
            str(row.node_hash_b),
            str(int(row.edge_count or 0)),
            str(row.edge_hash_a),
            str(row.edge_hash_b),
        )
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def layout_signature(topology_digest: str, *, engine: str) -> str:
    """Fingerprint everything the stored coordinates depend on.

    Topology alone is not enough. The Node engine and the numpy approximation
    solve the same graph to different coordinates, so a project laid out once by
    the fallback would otherwise keep approximation coordinates forever while
    its neighbours got real ones: the topology never changes again, so the skip
    never lapses. Hashing the engine identity makes the fallback's output as
    stale as any other superseded layout.
    """

    payload = "|".join((NETWORK_GRAPH_LAYOUT_ALGORITHM, engine, topology_digest))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


__all__ = ["layout_signature", "layout_topology_digest"]
