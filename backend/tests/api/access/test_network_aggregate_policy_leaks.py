"""Network aggregates count only what the caller may count.

Stats, type facets, entity metrics, neighbour summaries and property facets are
all aggregates. Each is computed on the caller's governed session, so records
the caller cannot read are absent, and records whose requirements refuse
``aggregate`` are left out while their plain read still works. Every figure in
one response is taken over the same population, so none can be subtracted from
another to count what is hidden.

These call the builders directly against a real session rather than through
``GET /api/network/stats``, whose projection freshness contract has nothing to
do with access. The SQL, row-level security and the operation probes are real.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

import pytest
from sqlmodel import Session

from backend.api.network.entity_facets import (
    projected_neighbor_entity_ids,
    projected_neighbor_type_counts,
    projected_property_facets,
)
from backend.api.network.entity_metrics import projected_entity_metrics
from backend.api.network.projection_stats import (
    projected_network_stats_response,
    projected_network_type_counts,
)
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.network.projections import materialize_network_graph_projection
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.projects.projects import Project
from backend.models.workspaces.network_graph_projections import (
    NetworkGraphProjection,
    NetworkGraphProjectionEdge,
    NetworkGraphProjectionNode,
)
from backend.modules.permissions.disclosure import public_disclosure
from backend.tests.api.ontology.test_ontology_entity_property_filters import _seed_schools
from backend.tests.support.guest_access import (
    AthleteKeys,
    define_dimension,
    grant_principal,
    restrict_entity,
    restrict_operation,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


@dataclass
class _Graph:
    projection: NetworkGraphProjection
    hub: Entity
    peer: Entity
    secret: Entity
    defined: AthleteKeys


def _entity(session: Session, project: Project, name: str, entity_type: str) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=entity_type,
        canonical_name=name,
        properties={},
    )
    session.add(entity)
    session.flush()
    return entity


@pytest.fixture
def graph(db_session: Session, project: Project) -> _Graph:
    """A hub with one open neighbour and one restricted neighbour.

    The restricted entity is the only member of its type, which is the case where
    a type facet would announce a whole category of thing the caller cannot see.
    """
    hub = _entity(db_session, project, "Aggregate Hub", "person")
    peer = _entity(db_session, project, "Aggregate Peer", "person")
    secret = _entity(db_session, project, "Aggregate Secret", "classified_site")
    edges = []
    for target, kind in ((peer, "knows"), (secret, "controls")):
        edge = EntityRelationship(
            tenant_id=project.tenant_id,
            project_id=project.id,
            from_entity_id=hub.id,
            to_entity_id=target.id,
            relationship_type=kind,
            properties={},
        )
        db_session.add(edge)
        edges.append(edge)
    db_session.flush()
    projection = NetworkGraphProjection(
        tenant_id=project.tenant_id,
        project_id=project.id,
        node_count=3,
        edge_count=2,
        community_count=2,
        graph_signature="aggregate-signature",
        layout_algorithm="forceatlas2",
    )
    db_session.add(projection)
    db_session.flush()
    for index, (entity, community) in enumerate(((hub, 0), (peer, 0), (secret, 1))):
        db_session.add(
            NetworkGraphProjectionNode(
                projection_id=projection.id,
                tenant_id=project.tenant_id,
                entity_id=entity.id,
                x=float(index),
                y=0.0,
                degree=2 if entity is hub else 1,
                community=community,
                pagerank=0.1,
                betweenness=0.0,
                lod_rank=index,
            )
        )
    for index, edge in enumerate(edges):
        db_session.add(
            NetworkGraphProjectionEdge(
                projection_id=projection.id,
                tenant_id=project.tenant_id,
                relationship_id=edge.id,
                from_entity_id=edge.from_entity_id,
                to_entity_id=edge.to_entity_id,
                relationship_type=edge.relationship_type,
                lod_rank=index,
            )
        )
    db_session.flush()
    defined = define_dimension(db_session, project, "clearance", ["secret", "analyst"])
    return _Graph(projection, hub, peer, secret, defined)


@contextmanager
def _as(project: Project, user: User) -> Iterator[None]:
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(user.id), viewer_project_id=project.id)),
    ):
        yield


def _grant(session: Session, graph: _Graph, user: User, *values: str) -> None:
    grant_principal(session, graph.defined, AccessPrincipal("user", str(user.id)), *values)


def test_stats_leave_out_a_record_the_caller_cannot_read(
    db_session: Session, project: Project, normal_user: User, graph: _Graph
) -> None:
    restrict_entity(db_session, graph.defined, graph.secret.id, "secret")

    with _as(project, normal_user):
        body = projected_network_stats_response(db_session, projection=graph.projection)
    assert body["type_counts"] == {"person": 2}, "a type whose only member is hidden is absent"
    assert body["relationship_type_counts"] == {"knows": 1}
    assert body["node_count"] == sum(body["type_counts"].values()) == 2
    assert body["edge_count"] == sum(body["relationship_type_counts"].values()) == 1
    assert sum(item["size"] for item in body["communities"]) == body["node_count"]

    _grant(db_session, graph, normal_user, "secret")
    with _as(project, normal_user):
        body = projected_network_stats_response(db_session, projection=graph.projection)
        facets = projected_network_type_counts(db_session, projection=graph.projection)
    assert (body["node_count"], body["edge_count"]) == (3, 2)
    assert body["type_counts"] == {"person": 2, "classified_site": 1}
    assert tuple(page["items"] for page in facets) == (
        body["type_counts"],
        {"controls": 1, "knows": 1},
    )
    assert all(page["page"]["complete"] for page in facets)


def test_an_aggregate_only_restriction_removes_the_record_from_every_aggregate(
    db_session: Session, project: Project, normal_user: User, graph: _Graph
) -> None:
    restrict_operation(db_session, graph.defined, "entity", graph.secret.id, "aggregate", "analyst")
    projection = graph.projection

    with _as(project, normal_user):
        assert db_session.get(Entity, graph.secret.id) is not None, "the plain read still works"
        stats = projected_network_stats_response(db_session, projection=projection)
        types = projected_network_type_counts(db_session, projection=projection)
        metrics = projected_entity_metrics(
            db_session, projection=projection, entity_id=graph.hub.id
        )
        secret_metrics = projected_entity_metrics(
            db_session, projection=projection, entity_id=graph.secret.id
        )
        neighbour_types = projected_neighbor_type_counts(
            db_session, projection=projection, entity_id=graph.hub.id
        )
        neighbours = projected_neighbor_entity_ids(
            db_session, projection=projection, entity_id=graph.hub.id, limit=10
        )
    assert (stats["node_count"], stats["edge_count"]) == (2, 1)
    assert tuple(page["items"] for page in types) == ({"person": 2}, {"knows": 1})
    assert (metrics["degree"], metrics["out_degree"], metrics["in_degree"]) == (1, 1, 0)
    assert metrics["pagerank"] > 0, "metrics use the caller-visible subgraph"
    assert secret_metrics["status"] == "withheld"
    assert neighbour_types == {
        "relationship_types": {"knows": 1},
        "total": 1,
        "source": "network_graph_projection",
    }
    assert set(neighbours["entity_ids"]) == {str(graph.peer.id), str(graph.secret.id)}, (
        "listing neighbours is a read, which the aggregate rule does not restrict"
    )

    _grant(db_session, graph, normal_user, "analyst")
    with _as(project, normal_user):
        metrics = projected_entity_metrics(
            db_session, projection=projection, entity_id=graph.hub.id
        )
        neighbour_types = projected_neighbor_type_counts(
            db_session, projection=projection, entity_id=graph.hub.id
        )
    assert metrics["degree"] == 2
    assert neighbour_types["relationship_types"] == {"controls": 1, "knows": 1}


def test_neighbour_reads_hide_unreadable_and_embed_restricted_neighbours(
    db_session: Session, project: Project, normal_user: User, graph: _Graph
) -> None:
    restrict_entity(db_session, graph.defined, graph.secret.id, "secret")
    restrict_operation(db_session, graph.defined, "entity", graph.peer.id, "embed", "analyst")

    with _as(project, normal_user):
        signed_in = projected_neighbor_entity_ids(
            db_session, projection=graph.projection, entity_id=graph.hub.id, limit=10
        )
        with public_disclosure():
            public = projected_neighbor_entity_ids(
                db_session, projection=graph.projection, entity_id=graph.hub.id, limit=10
            )
            public_types = projected_neighbor_type_counts(
                db_session, projection=graph.projection, entity_id=graph.hub.id
            )
    assert signed_in["entity_ids"] == [str(graph.peer.id)]
    assert (signed_in["total"], signed_in["has_more"]) == (1, False)
    assert public["entity_ids"] == []
    assert public["total"] == 0
    assert public_types["total"] == 0


def test_metrics_of_an_unreadable_entity_are_not_in_the_projection(
    db_session: Session, project: Project, normal_user: User, graph: _Graph
) -> None:
    restrict_entity(db_session, graph.defined, graph.secret.id, "secret")
    with _as(project, normal_user):
        metrics = projected_entity_metrics(
            db_session, projection=graph.projection, entity_id=graph.secret.id
        )
        hub = projected_entity_metrics(
            db_session, projection=graph.projection, entity_id=graph.hub.id
        )
    assert metrics["status"] == "not_in_projection"
    assert hub["degree"] == 1


def test_property_facets_leave_out_aggregate_refused_entities_and_fields(
    db_session: Session, project: Project, normal_user: User
) -> None:
    wisconsin, illinois, _office = _seed_schools(db_session, project)
    projection = materialize_network_graph_projection(
        db_session, project_id=project.id, tenant_id=project.tenant_id
    )
    db_session.commit()
    defined = define_dimension(db_session, project, "benchmark", ["analyst"])
    restrict_operation(db_session, defined, "entity", wisconsin.id, "aggregate", "analyst")
    restrict_operation(
        db_session,
        defined,
        "entity",
        illinois.id,
        "aggregate",
        "analyst",
        property_name="enrollment",
    )

    def facets() -> dict[str, dict]:
        with _as(project, normal_user):
            rows = projected_property_facets(db_session, projection=projection, entity_type=None)
        return {row["key"]: row for row in rows}

    refused = facets()
    assert {value["value"] for value in refused["state"]["values"]} == {"IL"}
    assert "enrollment" not in refused, "the field refusal removes Illinois' only remaining value"

    grant_principal(db_session, defined, AccessPrincipal("user", str(normal_user.id)), "analyst")
    admitted = facets()
    assert {value["value"] for value in admitted["state"]["values"]} == {"WI", "IL"}
    assert admitted["enrollment"]["kind"] == "range"
