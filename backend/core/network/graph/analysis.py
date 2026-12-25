"""NetworkX graph analysis, limiting, and serialization helpers."""

import logging
import uuid

import networkx as nx
from sqlmodel import Session, col, select

from backend.core.network.graph.builder import build_project_graph
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.modules.ontology.read_models.service import relationship_graph_edge_payload

logger = logging.getLogger(__name__)

__all__ = [
    "build_project_graph",
    "compute_centralities",
    "compute_graph_stats",
    "detect_communities",
    "find_shortest_path",
    "get_ego_subgraph",
    "get_neighbor_type_counts",
    "get_property_facets",
    "get_relationship_type_counts",
    "get_type_counts",
    "limit_graph",
    "limit_graph_edges",
    "relationship_type_for_edge",
    "serialise_entity_graph",
]

_BETWEENNESS_EXACT_NODE_LIMIT = 1000
_BETWEENNESS_SAMPLE_CAP = 128
_BETWEENNESS_SAMPLE_SEED = 42


def compute_centralities(G: nx.DiGraph) -> dict[str, dict[str, float]]:
    """Compute degree, PageRank, and betweenness centrality for all nodes.

    Uses bounded, seeded k-sampling for betweenness when n > 1000 to keep
    scheduler-side projection refreshes deterministic and tractable.
    """
    if G.number_of_nodes() == 0:
        return {}

    degree = dict(G.degree())
    try:
        pagerank = nx.pagerank(G, max_iter=100)
    except nx.PowerIterationFailedConvergence:
        pagerank = {n: 1.0 / G.number_of_nodes() for n in G.nodes()}

    n = G.number_of_nodes()
    k = min(_BETWEENNESS_SAMPLE_CAP, n) if n > _BETWEENNESS_EXACT_NODE_LIMIT else None
    betweenness = nx.betweenness_centrality(
        G,
        k=k,
        seed=_BETWEENNESS_SAMPLE_SEED if k is not None else None,
    )

    result = {}
    for node in G.nodes():
        result[node] = {
            "degree": degree.get(node, 0),
            "pagerank": round(pagerank.get(node, 0.0), 6),
            "betweenness": round(betweenness.get(node, 0.0), 6),
        }
    return result


def detect_communities(G: nx.DiGraph) -> dict[str, int]:
    """Detect communities using Louvain on the undirected projection.

    Returns {node_id: community_index}.
    """
    if G.number_of_nodes() == 0:
        return {}

    undirected = G.to_undirected()
    try:
        communities = nx.community.louvain_communities(undirected, seed=42)
    except Exception:
        logger.debug("Louvain failed, assigning all to community 0")
        return {n: 0 for n in G.nodes()}

    mapping = {}
    for idx, community in enumerate(communities):
        for node in community:
            mapping[node] = idx
    return mapping


def get_ego_subgraph(
    G: nx.DiGraph,
    center_id: str,
    hops: int = 1,
) -> nx.DiGraph:
    """Extract a k-hop ego network around center_id (both directions)."""
    if center_id not in G:
        return nx.DiGraph()

    undirected = G.to_undirected()
    neighbors = nx.single_source_shortest_path_length(undirected, center_id, cutoff=hops)
    return G.subgraph(neighbors.keys()).copy()


def find_shortest_path(
    G: nx.DiGraph,
    source: str,
    target: str,
) -> list[str] | None:
    """Find shortest path on the undirected projection.

    Returns the list of node IDs in the path, or None if no path exists.
    """
    undirected = G.to_undirected()
    try:
        return nx.shortest_path(undirected, source, target)
    except (nx.NodeNotFound, nx.NetworkXNoPath):
        return None


def compute_graph_stats(G: nx.DiGraph) -> dict:
    """Compute global graph statistics."""
    n = G.number_of_nodes()
    e = G.number_of_edges()

    if n == 0:
        return {
            "node_count": 0,
            "edge_count": 0,
            "density": 0.0,
            "avg_degree": 0.0,
            "avg_clustering": 0.0,
            "components": 0,
            "largest_component_size": 0,
        }

    undirected = G.to_undirected()
    components = list(nx.connected_components(undirected))

    return {
        "node_count": n,
        "edge_count": e,
        "density": round(nx.density(G), 6),
        "avg_degree": round(2 * e / n, 2) if n > 0 else 0.0,
        "avg_clustering": round(nx.average_clustering(undirected), 4),
        "components": len(components),
        "largest_component_size": (max(len(c) for c in components) if components else 0),
    }


def limit_graph(
    G: nx.DiGraph,
    max_nodes: int,
    centralities: dict[str, dict[str, float]],
) -> nx.DiGraph:
    """Prune graph to top-N nodes by PageRank, keeping induced subgraph."""
    if G.number_of_nodes() <= max_nodes:
        return G

    ranked = sorted(
        centralities.items(),
        key=lambda x: x[1].get("pagerank", 0.0),
        reverse=True,
    )
    top_nodes = {node_id for node_id, _ in ranked[:max_nodes]}
    return G.subgraph(top_nodes).copy()


def limit_graph_edges(
    G: nx.DiGraph,
    max_edges: int,
    centralities: dict[str, dict[str, float]],
) -> tuple[nx.DiGraph, bool]:
    """Prune graph edges to a stable, importance-ranked render window."""

    if G.number_of_edges() <= max_edges:
        return G, False

    node_ranks = {
        node_id: rank
        for rank, (node_id, _metrics) in enumerate(
            sorted(
                centralities.items(),
                key=lambda item: (
                    -float(item[1].get("pagerank", 0.0) or 0.0),
                    -float(item[1].get("degree", 0.0) or 0.0),
                    item[0],
                ),
            )
        )
    }
    fallback_rank = len(node_ranks)
    ranked_edges = sorted(
        G.edges(data=True),
        key=lambda edge: (
            min(
                node_ranks.get(str(edge[0]), fallback_rank),
                node_ranks.get(str(edge[1]), fallback_rank),
            ),
            node_ranks.get(str(edge[0]), fallback_rank)
            + node_ranks.get(str(edge[1]), fallback_rank),
            str(edge[2].get("id") or ""),
            str(edge[0]),
            str(edge[1]),
        ),
    )

    limited = nx.DiGraph()
    limited.add_nodes_from(G.nodes(data=True))
    for source, target, data in ranked_edges[:max_edges]:
        limited.add_edge(source, target, **dict(data))
    return limited, True


def get_type_counts(G: nx.DiGraph) -> dict[str, int]:
    """Count nodes by entity_type."""
    counts: dict[str, int] = {}
    for _, data in G.nodes(data=True):
        etype = data.get("entity_type", "unknown")
        counts[etype] = counts.get(etype, 0) + 1
    return counts


def relationship_type_for_edge(
    source: str,
    target: str,
    data: dict,
) -> tuple[str, dict | None]:
    """Return the type of a relationship already admitted by the reader."""
    return str(data.get("relationship_type", "unknown")), None


def get_relationship_type_counts(G: nx.DiGraph) -> dict[str, int]:
    """Count edges by relationship_type."""
    counts: dict[str, int] = {}
    for _src, _tgt, data in G.edges(data=True):
        rtype = str(data.get("relationship_type", "unknown"))
        counts[rtype] = counts.get(rtype, 0) + 1
    return counts


def serialise_entity_graph(
    G: nx.DiGraph,
    entity_lookup: dict[str, Entity],
    centralities: dict[str, dict[str, float]],
    communities: dict[str, int],
) -> tuple[list[dict], list[dict]]:
    """Render a post-limit entity graph into the ``(nodes, edges)`` shape
    shared by the HTTP ``/network/graph`` endpoint and the network
    publish adapter. Centralities are copied per-node so the returned
    dicts don't alias the caller's cache.

    The graph and the entities are read on the caller's governed session, so
    they hold only records the caller may read; ``entities.properties`` holds
    only open values.
    """
    nodes: list[dict] = []
    for node_id in G.nodes():
        entity = entity_lookup.get(node_id)
        if entity is None:
            continue
        metrics = dict(centralities.get(node_id, {}))
        metrics["community"] = communities.get(node_id, 0)
        profile = getattr(entity, "_lodge_entity_profile", None)
        label = profile.display_name if profile is not None else entity.canonical_name
        properties = (
            dict(profile.profile_properties or {})
            if profile is not None
            else dict(entity.properties or {})
        )
        nodes.append(
            {
                "id": node_id,
                "label": label or entity.canonical_name,
                "entity_type": entity.entity_type,
                "properties": properties,
                "mention_count": entity.mention_count or 0,
                "source_document_count": len(entity.source_documents or []),
                "metrics": metrics,
            }
        )

    edges: list[dict] = []
    for src, tgt, data in G.edges(data=True):
        edge = {
            "id": data.get("id", ""),
            "source": src,
            "target": tgt,
            "relationship_type": str(data.get("relationship_type", "unknown")),
        }
        edge.update(relationship_graph_edge_payload(data))
        edges.append(edge)
    return nodes, edges


def get_neighbor_type_counts(
    session: Session,
    project_id: uuid.UUID,
    entity_id: uuid.UUID,
) -> dict:
    """Get relationship type counts for a specific entity's readable connections."""
    rels = session.exec(
        select(EntityRelationship).where(
            EntityRelationship.project_id == project_id,
            (EntityRelationship.from_entity_id == entity_id)
            | (EntityRelationship.to_entity_id == entity_id),
        )
    ).all()

    type_counts: dict[str, int] = {}
    for r in rels:
        type_counts[r.relationship_type] = type_counts.get(r.relationship_type, 0) + 1

    return {"relationship_types": type_counts, "total": len(rels)}


def get_property_facets(
    session: Session,
    project_id: uuid.UUID,
    entity_type: str | None = None,
) -> dict[str, dict[str, int]]:
    """Get distinct open property keys and value counts for readable entities.

    Returns {property_key: {value: count}} for faceted filtering.
    """
    query = select(Entity).where(
        Entity.project_id == project_id,
        col(Entity.archived_at).is_(None),
    )
    if entity_type:
        query = query.where(Entity.entity_type == entity_type)

    entities = session.exec(query).all()

    facets: dict[str, dict[str, int]] = {}
    for entity in entities:
        props = entity.properties if isinstance(entity.properties, dict) else {}
        for key, val in props.items():
            if val is None or val == "":
                continue
            val_str = str(val)[:100]
            if key not in facets:
                facets[key] = {}
            facets[key][val_str] = facets[key].get(val_str, 0) + 1

    # Only return facets with reasonable cardinality (skip unique-per-entity fields)
    return {k: v for k, v in facets.items() if 1 < len(v) <= 50}
