"""Record access on the geographic read paths.

A coordinate is not a label: in the geographic space a node's x/y are a
facility's position. Every geographic read is selected by a bounding box, so
anything a caller can observe that varies with the box IS the coordinate: a
node still present in the payload, an edge to nowhere, or an "of M in view"
count that includes what the payload left out. These tests assert PARITY -- the
count, the node list and the edge list all describing the population the
caller may read -- and then the endgame directly: a box drawn tightly around a
restricted facility answers exactly what a box around empty ground does.

The governed session decides the population, so the same reads return the
facility to a reader who holds its key. The packed geographic artifact is
cached per projection and served to every caller, so it never contains a
restricted record, whoever reads it.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager

import pytest
from sqlmodel import Session, col, select, update

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.network.projections import materialize_network_graph_projection
from backend.core.network.projections.binary.builders_geo_window import (
    build_network_graph_binary_geo_window,
)
from backend.core.network.projections.windows.loader import load_projected_graph_window
from backend.core.network.projections.windows.loader_geo import load_geo_projected_graph_tile
from backend.core.network.projections.windows.ranking import (
    projected_geo_node_page,
    projected_spatial_node_count,
)
from backend.core.network.projections.windows.space import SPACE_LNGLAT
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.projects.projects import Project
from backend.models.workspaces.network_graph_projections import (
    NetworkGraphProjection,
    NetworkGraphProjectionNode,
)
from backend.modules.permissions import add_member
from backend.modules.permissions.disclosure import public_disclosure
from backend.tests.support.acting_person import join_organization
from backend.tests.support.guest_access import (
    AthleteKeys,
    define_dimension,
    grant_principal,
    restrict_entity,
    restrict_operation,
)

pytestmark = pytest.mark.integration

_HUNTSVILLE = (-86.586, 34.730)
_SEATTLE = (-122.335, 47.608)
_HUNTSVILLE_BBOX = (-87.0, 34.0, -86.0, 35.5)
# The last box a binary search would draw: a tenth of a degree around Seattle,
# holding the restricted facility and nothing else.
_SEATTLE_BBOX = (-122.4, 47.55, -122.25, 47.65)


@pytest.fixture(autouse=True)
def reader(db_session: Session, project: Project, normal_user: User) -> None:
    """An ordinary member who may read the project but holds no key."""
    join_organization(db_session, normal_user, project.tenant_id)
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="viewer",
        added_by=project.owner_id,
    )
    db_session.commit()


def _facility(project: Project, name: str) -> Entity:
    return Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="facility",
        canonical_name=name,
        mention_count=5,
        properties={},
    )


def _place(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    positions: dict[uuid.UUID, tuple[float, float]],
) -> None:
    """Write coordinates onto projected nodes, standing in for placement."""
    for rank, (entity_id, (lon, lat)) in enumerate(positions.items()):
        session.execute(
            update(NetworkGraphProjectionNode)
            .where(col(NetworkGraphProjectionNode.projection_id) == projection.id)
            .where(col(NetworkGraphProjectionNode.entity_id) == entity_id)
            .values(geo_x=lon, geo_y=lat, geo_lod_rank=rank)
        )
    session.execute(
        update(NetworkGraphProjection)
        .where(col(NetworkGraphProjection.id) == projection.id)
        .values(
            geo_node_count=len(positions),
            geo_unplaceable_count=0,
            geo_placement_signature="placement-signature-1",
        )
    )
    session.commit()
    session.refresh(projection)


def _seed(
    session: Session,
    project: Project,
    *,
    protected_at: tuple[float, float] = _HUNTSVILLE,
) -> tuple[NetworkGraphProjection, Entity, Entity, AthleteKeys]:
    """One open facility and one restricted facility, joined by a supply link."""
    open_facility = _facility(project, "Open Plant")
    protected = _facility(project, "Classified Plant")
    session.add_all([open_facility, protected])
    session.flush()
    session.add(
        EntityRelationship(
            tenant_id=project.tenant_id,
            project_id=project.id,
            from_entity_id=open_facility.id,
            to_entity_id=protected.id,
            relationship_type="supplies",
            properties={},
        )
    )
    session.commit()
    projection = materialize_network_graph_projection(
        session, project_id=project.id, tenant_id=project.tenant_id
    )
    session.commit()
    _place(
        session,
        projection=projection,
        positions={open_facility.id: _HUNTSVILLE, protected.id: protected_at},
    )
    defined = define_dimension(session, project, "clearance", ["secret", "public"])
    # The fixture session cannot reload a record it may no longer read.
    session.refresh(protected)
    session.expunge(protected)
    restrict_entity(session, defined, protected.id, "secret")
    return projection, open_facility, protected, defined


@contextmanager
def _as(project: Project, user: User) -> Iterator[None]:
    with tenant_scope(project.tenant_id), principal_scope(AccessPrincipal("user", str(user.id))):
        yield


def _entitle(session: Session, defined: AthleteKeys, user: User) -> None:
    grant_principal(session, defined, AccessPrincipal("user", str(user.id)), "secret")


def _count(session: Session, projection: NetworkGraphProjection, bbox=_HUNTSVILLE_BBOX) -> int:
    return projected_spatial_node_count(
        session, projection=projection, bbox=bbox, space=SPACE_LNGLAT
    )


def _tile(session: Session, projection: NetworkGraphProjection, bbox=_HUNTSVILLE_BBOX):
    return load_geo_projected_graph_tile(
        session, projection=projection, bbox=bbox, max_nodes=64, max_edges=256
    )


def _window(session: Session, projection: NetworkGraphProjection, bbox=_HUNTSVILLE_BBOX):
    return load_projected_graph_window(
        session,
        projection=projection,
        max_nodes=64,
        max_edges=256,
        bbox=bbox,
        space=SPACE_LNGLAT,
    )


def test_page_tile_window_and_count_describe_one_population(
    db_session: Session, project: Project, normal_user: User
) -> None:
    projection, open_facility, protected, _defined = _seed(db_session, project)

    with _as(project, normal_user):
        page, has_more = projected_geo_node_page(
            db_session, projection=projection, bbox=_HUNTSVILLE_BBOX, max_nodes=64
        )
        tile = _tile(db_session, projection)
        window = _window(db_session, projection)
        count = _count(db_session, projection)

    assert [row.entity_id for row in page] == [open_facility.id]
    assert has_more is False
    assert {node[0] for node in tile.nodes} == {str(open_facility.id)}
    assert tile.edges == []
    assert [node["id"] for node in window.nodes] == [str(open_facility.id)]
    assert window.edges == []
    assert window.type_counts == {"facility": 1}
    assert str(protected.id) not in repr(window) + repr(tile)
    assert count == len(page) == 1


def test_an_entitled_reader_gets_the_facility_its_coordinate_and_the_exact_count(
    db_session: Session, project: Project, normal_user: User
) -> None:
    projection, open_facility, protected, defined = _seed(db_session, project)
    _entitle(db_session, defined, normal_user)

    with _as(project, normal_user):
        tile = _tile(db_session, projection)
        window = _window(db_session, projection)
        count = _count(db_session, projection)

    assert {node[0] for node in tile.nodes} == {str(open_facility.id), str(protected.id)}
    assert len(tile.edges) == 1
    allowed = next(node for node in window.nodes if node["id"] == str(protected.id))
    assert (allowed["x"], allowed["y"]) == _HUNTSVILLE
    assert allowed["lod_rank"] is not None
    assert count == 2


def test_a_restricted_facility_is_not_hydrated_as_out_of_view_context(
    db_session: Session, project: Project, normal_user: User
) -> None:
    """An out-of-viewport endpoint is fetched by id, not by box: the second door."""
    projection, open_facility, _protected, _defined = _seed(
        db_session, project, protected_at=_SEATTLE
    )
    with _as(project, normal_user):
        tile = _tile(db_session, projection)
    assert [node[0] for node in tile.nodes] == [str(open_facility.id)]
    assert tile.edges == []


def test_shrinking_the_box_onto_the_restricted_facility_reports_nothing(
    db_session: Session, project: Project, normal_user: User
) -> None:
    projection, _open_facility, protected, defined = _seed(
        db_session, project, protected_at=_SEATTLE
    )
    with _as(project, normal_user):
        assert _count(db_session, projection, _SEATTLE_BBOX) == 0
        assert _tile(db_session, projection, _SEATTLE_BBOX).nodes == []
    _entitle(db_session, defined, normal_user)
    with _as(project, normal_user):
        assert _count(db_session, projection, _SEATTLE_BBOX) == 1
        in_view = [
            node[0] for node in _tile(db_session, projection, _SEATTLE_BBOX).nodes if node[12]
        ]
        assert in_view == [str(protected.id)]


def test_an_embed_restriction_shrinks_only_the_public_population(
    db_session: Session, project: Project, normal_user: User
) -> None:
    projection, open_facility, protected, defined = _seed(db_session, project)
    _entitle(db_session, defined, normal_user)
    restrict_operation(db_session, defined, "entity", open_facility.id, "embed", "public")

    with _as(project, normal_user):
        assert _count(db_session, projection) == 2
        with public_disclosure():
            page, _ = projected_geo_node_page(
                db_session, projection=projection, bbox=_HUNTSVILLE_BBOX, max_nodes=64
            )
            public_count = _count(db_session, projection)
            public_tile = _tile(db_session, projection)
    assert [row.entity_id for row in page] == [protected.id]
    assert public_count == 1
    assert [node[0] for node in public_tile.nodes] == [str(protected.id)]
    assert public_tile.edges == []


def test_the_packed_geographic_artifact_never_holds_a_restricted_facility(
    db_session: Session, project: Project, normal_user: User
) -> None:
    """The artifact is cached per projection and served to whoever asks next."""
    projection, _open_facility, _protected, defined = _seed(db_session, project)
    _entitle(db_session, defined, normal_user)

    with _as(project, normal_user):
        _data, artifact = build_network_graph_binary_geo_window(
            db_session,
            projection=projection,
            max_nodes=64,
            max_edges=256,
            include_labels=True,
            bbox=_HUNTSVILLE_BBOX,
        )
    assert artifact["node_count"] == 1
    assert artifact["in_bbox_placed_count"] == 1
    assert artifact["edge_count"] == 0


def test_the_projection_row_still_carries_the_placement(
    db_session: Session, project: Project, normal_user: User
) -> None:
    """Placement is not the enforcement point: the stored row keeps its coordinate."""
    projection, _open_facility, protected, defined = _seed(db_session, project)
    _entitle(db_session, defined, normal_user)
    with _as(project, normal_user):
        row = db_session.exec(
            select(NetworkGraphProjectionNode)
            .where(col(NetworkGraphProjectionNode.projection_id) == projection.id)
            .where(col(NetworkGraphProjectionNode.entity_id) == protected.id)
        ).one()
    assert (row.geo_x, row.geo_y) == _HUNTSVILLE
