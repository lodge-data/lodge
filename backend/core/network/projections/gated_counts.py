"""Projection totals taken over the population one caller may count.

Every network surface publishes three figures about a projection: how many
entities, how many relationships, how many communities. The
``network_graph_projections`` row counts everything, so beside payloads that
omit hidden records it would say how much is hidden. These totals are taken
over the projection rows row-level security returns to the caller, minus the
records whose requirements refuse the counting operation (``aggregate`` by
default, plus ``embed`` inside public disclosure).

A project whose graph records carry no requirement (no restricted entity,
relationship, protected property, operation restriction, hold or enabled
classification rule) and that holds no records of another project returns the
same rows to every caller, so its totals are the stored projection figures and
cost one probe. Requirements on its other assets (files, documents, tables) do
not change what a graph read returns. A projection holding another project's
nodes is counted over the visible rows instead: its stored figures include
records the caller may not read. Otherwise the visible rows are counted on the
governed session, and the operation's
requirements (``record_admission.required_operations``) are asked once per
record kind with the projection's rows as the candidate list.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import text
from sqlmodel import Session

from backend.models.workspaces.network_graph_projections import NetworkGraphProjection
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.caller_dependence import (
    graph_dependence_select,
)
from backend.modules.permissions.data_access.record_admission import (
    assert_governed,
    required_operations,
)
from backend.modules.permissions.data_access.rules import AccessOperation


@dataclass(frozen=True)
class GatedProjectionCounts:
    """What one caller may know about a projection's size."""

    # Deliberately NOT named node_count/edge_count/community_count. Those are the
    # projection row's ungated columns, and a contract forbids publishing them as
    # response totals; sharing the names would make every use of this dataclass
    # indistinguishable from the leak it replaces.
    entities: int
    relationships: int
    communities: int
    # Visible records the counting operation refuses. Records the caller cannot
    # read at all are absent from every row the session returns and are never
    # named here.
    denied_entity_ids: frozenset[uuid.UUID]
    denied_relationship_ids: frozenset[uuid.UUID]
    community_sizes: tuple[tuple[int, int], ...] | None = None
    analysis_request_id: uuid.UUID | None = None


def project_has_record_access(session: Session, project_id: uuid.UUID) -> bool:
    """Whether reads of ``project_id``'s graph can differ between callers now.

    True while a graph record of the project is restricted or the project links
    to another project's records (``GRAPH_DEPENDENCE_COLUMNS``). A tuple that once
    restricted a since-opened record, or that restricts only files, documents or
    tables, does not count.
    """
    return any(
        session.execute(
            text(f"SELECT {graph_dependence_select()}"), {"project_id": project_id}
        ).one()
    )


# The projection's own rows feed the probe inside the statement, so a large
# projection never ships its identifier list to Python and back.
_DENIED_SQL = {
    AssetKind.ENTITY: text(
        "SELECT d.target_id FROM lodge_denied_access_operations(:project_id, 'entity', "
        "ARRAY(SELECT entity_id FROM network_graph_projection_nodes "
        "WHERE projection_id = :projection_id), :operation) d WHERE d.property_name = ''"
    ),
    AssetKind.RELATIONSHIP: text(
        "SELECT d.target_id FROM lodge_denied_access_operations(:project_id, 'relationship', "
        "ARRAY(SELECT relationship_id FROM network_graph_projection_edges "
        "WHERE projection_id = :projection_id), :operation) d WHERE d.property_name = ''"
    ),
}

_NODE_COUNTS_SQL = text(
    "SELECT count(*) AS entities "
    "FROM network_graph_projection_nodes WHERE projection_id = :projection_id "
    "AND NOT (entity_id = ANY(CAST(:denied_entities AS uuid[])))"
)

_EDGE_COUNT_SQL = text(
    "SELECT count(*) FROM network_graph_projection_edges WHERE projection_id = :projection_id "
    "AND NOT (relationship_id = ANY(CAST(:denied_relationships AS uuid[]))) "
    "AND NOT (from_entity_id = ANY(CAST(:denied_entities AS uuid[]))) "
    "AND NOT (to_entity_id = ANY(CAST(:denied_entities AS uuid[])))"
)


def _whole_target_denials(
    session: Session,
    projection: NetworkGraphProjection,
    kind: AssetKind,
    operation: AccessOperation,
) -> set[uuid.UUID]:
    """Visible projection records refused for ``operation`` as a whole."""
    denied: set[uuid.UUID] = set()
    for required in required_operations(operation):
        denied.update(
            session.execute(
                _DENIED_SQL[kind],
                {
                    "project_id": projection.project_id,
                    "projection_id": projection.id,
                    "operation": required,
                },
            ).scalars()
        )
    return denied


def gated_projection_counts(
    session: Session,
    projection: NetworkGraphProjection | None,
    *,
    operation: AccessOperation = "aggregate",
) -> GatedProjectionCounts:
    """The three published totals, over the records ``operation`` may count.

    ``communities`` is recounted rather than adjusted, because a community
    disappears entirely when its last countable member does. Relationships
    incident to a refused entity are left out with it: an edge count would
    otherwise state the refused entity's degree.
    """
    if projection is None:
        return GatedProjectionCounts(0, 0, 0, frozenset(), frozenset())
    if not project_has_record_access(session, projection.project_id):
        return GatedProjectionCounts(
            entities=int(projection.node_count or 0),
            relationships=int(projection.edge_count or 0),
            communities=int(projection.community_count or 0),
            denied_entity_ids=frozenset(),
            denied_relationship_ids=frozenset(),
        )

    # Row-level security decides which rows are counted, so a connection it does
    # not police would count the whole project.
    assert_governed(session)
    from backend.core.network.projections.viewer_requests import request_viewer_analysis

    analysis = request_viewer_analysis(session, projection, operation=operation)
    if analysis.request_id is not None:
        summary = analysis.summary
        return GatedProjectionCounts(
            entities=summary["entities"],
            relationships=summary["relationships"],
            communities=summary["communities_total"],
            denied_entity_ids=frozenset(),
            denied_relationship_ids=frozenset(),
            analysis_request_id=analysis.request_id,
        )
    denied_entities = _whole_target_denials(session, projection, AssetKind.ENTITY, operation)
    denied_relationships = _whole_target_denials(
        session, projection, AssetKind.RELATIONSHIP, operation
    )
    params = {
        "projection_id": projection.id,
        "denied_entities": sorted(denied_entities),
        "denied_relationships": sorted(denied_relationships),
    }
    nodes = session.execute(_NODE_COUNTS_SQL, params).one()
    relationships = int(session.execute(_EDGE_COUNT_SQL, params).scalar_one())
    communities = analysis.communities
    return GatedProjectionCounts(
        entities=int(nodes.entities),
        relationships=relationships,
        communities=(
            analysis.summary["communities_total"]
            if analysis.summary is not None
            else len(communities)
        ),
        community_sizes=(
            None if analysis.request_id else tuple((row["id"], row["size"]) for row in communities)
        ),
        analysis_request_id=analysis.request_id,
        denied_entity_ids=frozenset(denied_entities),
        denied_relationship_ids=frozenset(denied_relationships),
    )


__all__ = [
    "GatedProjectionCounts",
    "gated_projection_counts",
    "project_has_record_access",
]
