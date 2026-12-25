"""Valid-time bounds on graph window edges under canonical record access.

The interval on a restricted relationship IS the sensitive fact (dates of a
hidden employment or membership). Windows and tiles read on the caller's
governed session, so a reader without the relationship's key never receives
the edge, its type or its bounds, and an entitled reader receives all three.
A restricted endpoint takes its edges with it.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone

import pytest
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.network.projections.windows.loader_tile import load_projected_graph_tile
from backend.core.network.projections.windows.loader_window import (
    load_projected_graph_window,
)
from backend.core.network.projections.windows.space import SPACE_LNGLAT
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.models.workspaces.network_graph_projections import (
    NetworkGraphProjection,
    NetworkGraphProjectionEdge,
    NetworkGraphProjectionNode,
)
from backend.modules.permissions.disclosure import public_disclosure
from backend.modules.permissions.role_lookup import role_id_for_key
from backend.tests.support.acting_person import join_organization
from backend.tests.support.guest_access import (
    AthleteKeys,
    define_dimension,
    grant_principal,
    restrict_operation,
    restrict_record,
)

pytestmark = pytest.mark.integration

UTC = timezone.utc
_FROM = datetime(2019, 1, 1, tzinfo=UTC).timestamp()
_TO = datetime(2022, 12, 31, tzinfo=UTC).timestamp()
_BOX = (-1.0, -1.0, 2.0, 2.0)


def _seed_projected_edge(
    session: Session,
    project: Project,
    *,
    relationship_properties: dict,
) -> tuple[NetworkGraphProjection, EntityRelationship]:
    source = Entity(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Jane",
        properties={},
    )
    target = Entity(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Acme",
        properties={},
    )
    session.add_all([source, target])
    session.flush()
    relationship = EntityRelationship(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=source.id,
        to_entity_id=target.id,
        relationship_type="employed_by",
        properties=relationship_properties,
        valid_from=datetime(2019, 1, 1, tzinfo=UTC),
        valid_to=datetime(2022, 12, 31, tzinfo=UTC),
    )
    projection = NetworkGraphProjection(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        status="fresh",
        node_count=2,
        edge_count=1,
        graph_signature="test",
        layout_algorithm="test",
    )
    session.add_all([relationship, projection])
    session.flush()
    for index, entity in enumerate((source, target)):
        session.add(
            NetworkGraphProjectionNode(
                id=uuid.uuid4(),
                tenant_id=project.tenant_id,
                projection_id=projection.id,
                entity_id=entity.id,
                entity_type=entity.entity_type,
                label=entity.canonical_name,
                degree=1,
                pagerank=0.5,
                betweenness=0.0,
                community=0,
                x=float(index),
                y=float(index),
                geo_x=float(index),
                geo_y=float(index),
                geo_lod_rank=index,
                lod_rank=index,
                mention_count=1,
                source_document_count=0,
            )
        )
    session.add(
        NetworkGraphProjectionEdge(
            id=uuid.uuid4(),
            tenant_id=project.tenant_id,
            projection_id=projection.id,
            relationship_id=relationship.id,
            from_entity_id=source.id,
            to_entity_id=target.id,
            relationship_type="employed_by",
            lod_rank=0,
            source_community=0,
            target_community=0,
            intra_community=True,
        )
    )
    session.commit()
    return projection, relationship


@contextmanager
def _as(project: Project, principal: AccessPrincipal) -> Iterator[None]:
    with tenant_scope(project.tenant_id), principal_scope(principal):
        yield


def _windows(session: Session, projection: NetworkGraphProjection) -> dict[str, list]:
    """Every window shape, each read through a different loader."""
    filtered = load_projected_graph_window(
        session,
        projection=projection,
        max_nodes=10,
        max_edges=10,
        relationship_types=["employed_by"],
    )
    full = load_projected_graph_window(session, projection=projection, max_nodes=10, max_edges=10)
    compact = load_projected_graph_window(
        session, projection=projection, max_nodes=10, max_edges=10, compact=True
    )
    tile = load_projected_graph_tile(
        session, projection=projection, bbox=_BOX, max_nodes=10, max_edges=10
    )
    geographic = load_projected_graph_tile(
        session, projection=projection, bbox=_BOX, max_nodes=10, max_edges=10, space=SPACE_LNGLAT
    )
    return {
        "filtered": filtered.edges,
        "full": full.edges,
        "compact": compact.edges,
        "tile": tile.edges,
        "geographic": geographic.edges,
    }


def _bounds(edge) -> tuple[object, object, object]:
    if isinstance(edge, dict):
        return edge["relationship_type"], edge["valid_from"], edge["valid_to"]
    return edge[3], edge[8], edge[9]


def _reader(session: Session, project: Project, user: User) -> tuple[AccessPrincipal, AthleteKeys]:
    return (
        AccessPrincipal("user", str(user.id)),
        define_dimension(session, project, "hr", ["staff"]),
    )


@pytest.fixture(autouse=True)
def _reader_in_the_organization(
    db_session: Session, project: Project, admin_user: User, normal_user: User
) -> None:
    join_organization(db_session, normal_user, project.tenant_id)
    db_session.add(
        ProjectMember(
            project_id=project.id,
            user_id=normal_user.id,
            role_id=role_id_for_key(db_session, key="viewer", tenant_id=None),
            added_by=admin_user.id,
        )
    )
    db_session.commit()


def test_window_edges_carry_valid_time_bounds(
    db_session: Session, project: Project, normal_user: User
) -> None:
    projection, _relationship = _seed_projected_edge(
        db_session, project, relationship_properties={}
    )
    with _as(project, AccessPrincipal("user", str(normal_user.id))):
        windows = _windows(db_session, projection)
    for name, edges in windows.items():
        assert [_bounds(edge) for edge in edges] == [("employed_by", _FROM, _TO)], name


def test_a_restricted_relationship_and_its_window_reach_only_an_entitled_reader(
    db_session: Session, project: Project, normal_user: User
) -> None:
    projection, relationship = _seed_projected_edge(db_session, project, relationship_properties={})
    reader, defined = _reader(db_session, project, normal_user)
    restrict_record(db_session, defined, "entity_relationships", relationship.id, "staff")

    with _as(project, reader):
        hidden = _windows(db_session, projection)
    for name, edges in hidden.items():
        assert edges == [], name

    grant_principal(db_session, defined, reader, "staff")
    with _as(project, reader):
        entitled = _windows(db_session, projection)
    for name, edges in entitled.items():
        assert [_bounds(edge) for edge in edges] == [("employed_by", _FROM, _TO)], name


def test_a_restricted_endpoint_takes_its_node_and_edges_out_of_every_window(
    db_session: Session, project: Project, normal_user: User
) -> None:
    projection, relationship = _seed_projected_edge(db_session, project, relationship_properties={})
    reader, defined = _reader(db_session, project, normal_user)
    restrict_record(db_session, defined, "entities", relationship.from_entity_id, "staff")

    with _as(project, reader):
        tile = load_projected_graph_tile(
            db_session, projection=projection, bbox=_BOX, max_nodes=10, max_edges=10
        )
        geographic = load_projected_graph_tile(
            db_session,
            projection=projection,
            bbox=_BOX,
            max_nodes=10,
            max_edges=10,
            space=SPACE_LNGLAT,
        )
        full = load_projected_graph_window(
            db_session, projection=projection, max_nodes=10, max_edges=10
        )
    hidden = str(relationship.from_entity_id)
    # The projection-space tile is edge-driven, so with its only edge gone it
    # holds no node; the geographic tile is node-first and keeps the open one.
    assert tile.nodes == tile.edges == []
    assert geographic.edges == []
    assert [node[0] for node in geographic.nodes] == [str(relationship.to_entity_id)]
    assert hidden not in {node["id"] for node in full.nodes}
    assert full.edges == []


def test_an_embed_restricted_relationship_leaves_only_public_windows(
    db_session: Session, project: Project, normal_user: User
) -> None:
    projection, relationship = _seed_projected_edge(db_session, project, relationship_properties={})
    reader, defined = _reader(db_session, project, normal_user)
    restrict_operation(db_session, defined, "relationship", relationship.id, "embed", "staff")

    with _as(project, reader):
        signed_in = _windows(db_session, projection)
        with public_disclosure():
            public = _windows(db_session, projection)
    for name in signed_in:
        assert [_bounds(edge) for edge in signed_in[name]] == [("employed_by", _FROM, _TO)], name
        assert public[name] == [], name
