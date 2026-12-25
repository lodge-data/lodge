"""What the geographic paths COST, not just what they return.

Every property here is a scale property. The correctness of placement is
covered by ``test_ontology_geo_placement`` and the correctness of the window by
``test_network_graph_binary_geo_window``; these are the ones that decide
whether the same code is usable on a million-entity defence-industrial-base
project or only on a demo.

Counting statements rather than timing them: a timing assertion on a laptop
tells you about the laptop, but "how many round trips does creating one entity
cost" is the same number in every deployment and it is the number that turns a
million-entity ingest into two million round trips.
"""

from __future__ import annotations

import pytest
from sqlalchemy import event
from sqlmodel import Session, col, select

from backend.core.network.projections.binary import queries as binary_queries
from backend.core.network.projections.windows import ranking
from backend.core.network.projections.windows.ranking import projected_spatial_node_count
from backend.core.network.projections.windows.space import SPACE_LNGLAT
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_geo_positions import EntityGeoPosition
from backend.models.projects.projects import Project
from backend.models.workspaces.network_graph_projections import (
    NetworkGraphProjection,
    NetworkGraphProjectionNode,
)
from backend.modules.ontology.geo.bindings import GeoBinding
from backend.modules.ontology.geo.writer import (
    GEO_PLACEMENT_CHUNK,
    place_entities_for_type,
    unplace_entities_for_type,
)
from backend.modules.ontology.property_values.service import sync_entity_property_values
from backend.tests.support.geo_seed_helpers import create_facility_type

pytestmark = pytest.mark.unit

BINDING = GeoBinding(kind="lat_lon", lat_property="latitude", lon_property="longitude")


class _Statements:
    """SQL issued on one connection, recorded verbatim."""

    def __init__(self) -> None:
        self.sql: list[str] = []

    def against(self, table: str) -> list[str]:
        return [statement for statement in self.sql if table in statement]


@pytest.fixture
def statements(db_session: Session):
    recorded = _Statements()

    def _before_cursor_execute(_conn, _cursor, statement, *_args) -> None:
        recorded.sql.append(" ".join(statement.split()))

    connection = db_session.connection()
    event.listen(connection.engine, "before_cursor_execute", _before_cursor_execute)
    try:
        yield recorded
    finally:
        event.remove(connection.engine, "before_cursor_execute", _before_cursor_execute)


def _facility(
    session: Session,
    project: Project,
    *,
    name: str,
    entity_type: str = "facility",
    lat: float = 43.07,
    lon: float = -89.4,
) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=entity_type,
        canonical_name=name,
        properties={"latitude": lat, "longitude": lon},
    )
    session.add(entity)
    session.flush()
    return entity


def _bind(session: Session, project: Project, name: str = "facility") -> None:
    create_facility_type(session, project, name=name)
    session.flush()


def _position(session: Session, entity_id) -> EntityGeoPosition | None:
    return session.scalars(
        select(EntityGeoPosition).where(col(EntityGeoPosition.entity_id) == entity_id)
    ).one_or_none()


# --- the extraction write path ---------------------------------------------


def test_syncing_one_entity_never_reads_the_placement_table(
    db_session: Session,
    project: Project,
    statements: _Statements,
) -> None:
    """The +1 query per entity that a national-scale ingest cannot afford.

    ``sync_entity_property_values`` runs on every entity create and every
    merge, with exactly one entity. Asking "does a placement row already
    exist" there is one extra round trip per facility; the upsert derives the
    same answer from ``ON CONFLICT``.
    """

    _bind(db_session, project)
    entity = _facility(db_session, project, name="Plant")
    db_session.flush()
    statements.sql.clear()

    sync_entity_property_values(db_session, entity)
    db_session.flush()

    placement_sql = statements.against("entity_geo_positions")
    assert not [sql for sql in placement_sql if sql.upper().startswith("SELECT")], placement_sql
    assert _position(db_session, entity.id) is not None


def test_an_entity_of_an_unbound_type_writes_no_placement_row(
    db_session: Session,
    project: Project,
) -> None:
    """A bound project must not place everything it touches."""

    _bind(db_session, project)
    other = _facility(db_session, project, name="Acme Corp", entity_type="company")
    db_session.flush()

    sync_entity_property_values(db_session, other)
    db_session.flush()
    assert _position(db_session, other.id) is None


def test_an_unchanged_placement_is_not_rewritten(
    db_session: Session,
    project: Project,
) -> None:
    """The ON CONFLICT ``WHERE`` is load-bearing, not an optimisation.

    ``network_geo_placement_signature`` folds ``max(updated_at)`` over this
    table, so an unconditional DO UPDATE would touch every placement row on
    every entity write and re-run the projection's whole placement pass after
    every unrelated edit.
    """

    _bind(db_session, project)
    entity = _facility(db_session, project, name="Plant")
    sync_entity_property_values(db_session, entity)
    db_session.flush()
    db_session.expire_all()
    before = _position(db_session, entity.id).updated_at

    sync_entity_property_values(db_session, entity)
    db_session.flush()
    db_session.expire_all()
    assert _position(db_session, entity.id).updated_at == before


def test_a_corrected_coordinate_still_rewrites_the_row(
    db_session: Session,
    project: Project,
) -> None:
    """The other half of the same clause: a real change must land."""

    _bind(db_session, project)
    entity = _facility(db_session, project, name="Plant")
    sync_entity_property_values(db_session, entity)
    db_session.flush()
    db_session.expire_all()
    before = _position(db_session, entity.id).updated_at

    entity.properties = {"latitude": 47.6, "longitude": -122.3}
    sync_entity_property_values(db_session, entity)
    db_session.flush()
    db_session.expire_all()
    position = _position(db_session, entity.id)
    assert (position.lat, position.lon) == (47.6, -122.3)
    assert position.updated_at > before


# --- the type-wide passes ---------------------------------------------------


def test_placing_a_type_walks_every_chunk_by_key(
    db_session: Session,
    project: Project,
    statements: _Statements,
) -> None:
    """Keyset, not OFFSET.

    ``offset(n)`` makes Postgres walk and discard the n rows it already
    returned, so the pass is quadratic: at the inline cap that is forty chunks
    of linearly growing scan cost, and the ops backfill runs the same loop
    uncapped. The test asserts both halves -- no statement asks for an offset,
    and every entity across more than one chunk actually got placed.
    """

    count = GEO_PLACEMENT_CHUNK + 3
    entities = [_facility(db_session, project, name=f"Plant {index}") for index in range(count)]
    db_session.flush()
    statements.sql.clear()

    placed = place_entities_for_type(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="facility",
        binding=BINDING,
    )
    db_session.flush()

    assert placed == count
    assert not [sql for sql in statements.against("entities") if " OFFSET " in sql.upper()]
    assert all(_position(db_session, entity.id) is not None for entity in entities)


def _projection_with_placed_nodes(
    session: Session,
    project: Project,
    entities: list[Entity],
) -> NetworkGraphProjection:
    projection = NetworkGraphProjection(
        tenant_id=project.tenant_id,
        project_id=project.id,
        graph_signature="signature-1",
        layout_algorithm="test",
        node_count=len(entities),
        geo_node_count=len(entities),
    )
    session.add(projection)
    session.flush()
    for rank, entity in enumerate(entities):
        session.add(
            NetworkGraphProjectionNode(
                tenant_id=project.tenant_id,
                projection_id=projection.id,
                entity_id=entity.id,
                x=0.0,
                y=0.0,
                lod_rank=rank,
                geo_x=-89.4,
                geo_y=43.07,
                geo_lod_rank=rank,
            )
        )
    session.flush()
    return projection


def test_the_in_view_count_stops_at_the_cap(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A readout of "5,000 of 200,000+" is as useful as an exact figure.

    Uncapped, this counted every placed node a continental bounding box holds
    on every tile request -- once per pan, once per zoom. The probe reads one
    row past the cap so "exactly the cap" and "at least the cap" stay
    distinguishable, which is what the trailing ``+`` is rendered from.
    """

    entities = [_facility(db_session, project, name=f"Plant {index}") for index in range(4)]
    projection = _projection_with_placed_nodes(db_session, project, entities)
    monkeypatch.setattr(ranking, "GEO_IN_BBOX_COUNT_CAP", 2)

    counted = projected_spatial_node_count(
        db_session,
        projection=projection,
        bbox=(-180.0, -90.0, 180.0, 90.0),
        min_mention_count=0,
        space=SPACE_LNGLAT,
    )
    assert counted == 3, "one past the cap, so the readout can say '2+' rather than '2'"


def test_the_in_view_count_is_exact_below_the_cap(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Capping must not make a small region report a rounded number."""

    entities = [_facility(db_session, project, name=f"Plant {index}") for index in range(4)]
    projection = _projection_with_placed_nodes(db_session, project, entities)
    monkeypatch.setattr(ranking, "GEO_IN_BBOX_COUNT_CAP", 100)

    counted = projected_spatial_node_count(
        db_session,
        projection=projection,
        bbox=(-180.0, -90.0, 180.0, 90.0),
        min_mention_count=0,
        space=SPACE_LNGLAT,
    )
    assert counted == 4


def test_the_packed_window_count_stops_at_the_same_cap(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The binary artifact's own count query carries the same bound.

    Two statements answer the same question for two artifacts; if only one of
    them is capped, the binary path -- which is the one a large project
    actually renders through -- keeps paying for the full scan.
    """

    entities = [_facility(db_session, project, name=f"Plant {index}") for index in range(4)]
    projection = _projection_with_placed_nodes(db_session, project, entities)
    monkeypatch.setattr(binary_queries, "GEO_IN_BBOX_COUNT_CAP", 2)

    counted = db_session.execute(
        binary_queries._geo_projection_window_node_count_sql(wrapped=False),
        {
            "projection_id": projection.id,
            "min_x": -180.0,
            "min_y": -90.0,
            "max_x": 180.0,
            "max_y": 90.0,
        },
    ).scalar_one()
    assert counted == 3


def test_unplacing_a_type_walks_every_chunk_by_key(
    db_session: Session,
    project: Project,
    statements: _Statements,
) -> None:
    """The uncapped twin, which is the worse of the two under OFFSET."""

    count = GEO_PLACEMENT_CHUNK + 3
    entities = [_facility(db_session, project, name=f"Plant {index}") for index in range(count)]
    db_session.flush()
    place_entities_for_type(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="facility",
        binding=BINDING,
    )
    db_session.flush()
    statements.sql.clear()

    removed = unplace_entities_for_type(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="facility",
    )
    db_session.flush()

    assert removed == count
    assert not [sql for sql in statements.against("entities") if " OFFSET " in sql.upper()]
    assert all(_position(db_session, entity.id) is None for entity in entities)
