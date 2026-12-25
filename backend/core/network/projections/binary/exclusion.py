"""Shared binary admission identity and exact worker-produced population counts.

Warm HTTP reads validate the authorized private admission clock.
They do not scan graph rows. A cold large request queues the existing artifact
worker; that worker counts the universal open population and publishes the exact
exclusions beside the artifact metadata.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from itertools import islice

from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import get_access_principal, in_http_request
from backend.core.network.projections.binary.build_control import inline_binary_work_fits
from backend.core.network.projections.binary.constants import (
    _COLOR_ARTIFACT_METADATA_MAX_ENTRIES,
    _WINDOW_METADATA_MAX_ENTRIES,
    NETWORK_GRAPH_BINARY_COLOR_METADATA_KEY,
    NETWORK_GRAPH_BINARY_FORMAT,
    NETWORK_GRAPH_BINARY_IDS_METADATA_KEY,
    NETWORK_GRAPH_BINARY_METADATA_KEY,
    NETWORK_GRAPH_BINARY_OVERVIEW_METADATA_KEY,
    NETWORK_GRAPH_BINARY_SLIM_METADATA_KEY,
    NETWORK_GRAPH_BINARY_WINDOW_METADATA_KEY,
)
from backend.core.network.projections.binary.queries import (
    open_entity_predicate,
    open_relationship_predicate,
)
from backend.core.network.projections.binary.read_authority import prepare_binary_read
from backend.core.network.projections.gated_counts import project_has_record_access
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection

ARTIFACT_EXCLUSION_TOKEN_KEY = "policy_exclusion_token"


@dataclass(frozen=True)
class ArtifactExclusion:
    """Admission identity and exact excluded counts, when already calculated."""

    token: str
    count: int
    edge_count: int = 0
    counts_known: bool = True


NO_EXCLUSION = ArtifactExclusion(token="", count=0, edge_count=0)

_IDENTITY_SQL = text("SELECT lodge_network_binary_admission_identity(:projection_id)")
_COUNTS_SQL = text(f"""
    SELECT (SELECT count(*) FROM network_graph_projection_nodes node
            JOIN entities e ON e.id=node.entity_id
            WHERE node.projection_id=:projection_id {open_entity_predicate("e")}) AS nodes,
           (SELECT count(*) FROM network_graph_projection_edges edge
            WHERE edge.projection_id=:projection_id
            {open_relationship_predicate("edge")}) AS edges
""")


def artifact_source_identity(token: str) -> str:
    """The shared source clock, independent of a requesting principal's cache tag."""
    return token.partition(":viewer:")[0]


def _cached_counts(projection: NetworkGraphProjection, token: str) -> tuple[int, int] | None:
    metadata = projection.metadata_json or {}
    candidates = []
    for key in (
        NETWORK_GRAPH_BINARY_METADATA_KEY,
        NETWORK_GRAPH_BINARY_SLIM_METADATA_KEY,
        NETWORK_GRAPH_BINARY_OVERVIEW_METADATA_KEY,
        NETWORK_GRAPH_BINARY_IDS_METADATA_KEY,
    ):
        candidates.append(metadata.get(key))
    for key, bound in (
        (NETWORK_GRAPH_BINARY_WINDOW_METADATA_KEY, _WINDOW_METADATA_MAX_ENTRIES),
        (NETWORK_GRAPH_BINARY_COLOR_METADATA_KEY, _COLOR_ARTIFACT_METADATA_MAX_ENTRIES),
    ):
        children = metadata.get(key)
        if isinstance(children, dict):
            candidates.extend(islice(children.values(), bound))
    for artifact in candidates:
        if not isinstance(artifact, dict) or artifact.get("format") != NETWORK_GRAPH_BINARY_FORMAT:
            continue
        identity = artifact.get(ARTIFACT_EXCLUSION_TOKEN_KEY)
        if not isinstance(identity, str) or artifact_source_identity(
            identity
        ) != artifact_source_identity(token):
            continue
        nodes, edges = artifact.get("excluded_node_count"), artifact.get("excluded_edge_count")
        if (
            type(nodes) is int
            and 0 <= nodes <= projection.node_count
            and type(edges) is int
            and 0 <= edges <= projection.edge_count
        ):
            return nodes, edges
    return None


def artifact_exclusion_fields(exclusion: ArtifactExclusion) -> dict:
    if not exclusion.counts_known:
        raise ValueError("Packed graph publication requires exact open population counts")
    return {
        ARTIFACT_EXCLUSION_TOKEN_KEY: exclusion.token,
        "excluded_node_count": exclusion.count,
        "excluded_edge_count": exclusion.edge_count,
    }


def projection_artifact_exclusion(
    session: Session,
    *,
    projection: NetworkGraphProjection,
) -> ArtifactExclusion:
    """Validate admission cheaply; count only inside bounded reads or a builder."""
    if not project_has_record_access(session, projection.project_id):
        return NO_EXCLUSION
    prepare_binary_read(session, projection)
    identity = session.scalar(_IDENTITY_SQL, {"projection_id": projection.id})
    if not identity:
        raise PermissionError("Packed graph reader is unavailable")
    principal = get_access_principal()
    viewer = hashlib.sha256(
        f"{principal.kind}:{principal.principal_id}".encode() if principal else b"worker"
    ).hexdigest()
    token = f"open:admission:{identity}:viewer:{viewer}"
    memo = session.info.get("_network_binary_population_counts")
    if memo is not None and artifact_source_identity(memo.token) == artifact_source_identity(token):
        return ArtifactExclusion(token, memo.count, memo.edge_count)
    counts = _cached_counts(projection, token)
    if counts is not None:
        return ArtifactExclusion(token, *counts)
    if in_http_request() and not inline_binary_work_fits(projection):
        # These counts are never published. The large cache miss takes the
        # worker path, which computes and persists exact values before delivery.
        return ArtifactExclusion(token, 0, 0, counts_known=False)
    counts_row = session.execute(_COUNTS_SQL, {"projection_id": projection.id}).one()
    result = ArtifactExclusion(
        token,
        max(0, projection.node_count - counts_row.nodes),
        max(0, projection.edge_count - counts_row.edges),
    )
    session.info["_network_binary_population_counts"] = result
    return result
