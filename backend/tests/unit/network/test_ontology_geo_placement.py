"""The placement lifecycle: every path by which an entity gains or loses a position.

Placement is a derived sidecar, so the risk is not the resolver (which is pure
and covered by the matrix below) but the WRITE PATHS: bulk writers that rewrite
``entity_type`` or ``properties`` without going through property-value sync,
and the branch paths where a placement has to be cloned, promoted, or scoped.
Each of those gets a test here because each of them, left unhooked, produces a
map that is silently and confidently wrong.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import (
    main_branch_scope_for_promotion,
    project_branch_scope,
)
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_geo_positions import EntityGeoPosition
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.ontology.entity_types.crud import (
    create_type_definition,
    delete_type_definition,
    update_type_definition,
)
from backend.modules.ontology.entity_types.validation import InvalidPropertyError
from backend.modules.ontology.geo.bindings import GeoBinding, geo_bindings_for_project
from backend.modules.ontology.geo.placement import resolve_entity_placement
from backend.modules.ontology.geo.writer import (
    GEO_INLINE_PLACEMENT_LIMIT,
    GeoPlacementTooLargeError,
    place_entities_for_type,
    place_entity_type_page,
    unplace_entities_for_type,
)
from backend.modules.ontology.migration.properties import rename_entity_type_property
from backend.modules.ontology.property_values.service import sync_entity_property_values
from backend.modules.ontology.reclassify.service import reclassify
from backend.modules.project_branches.copy_on_write import ensure_working_copy
from backend.tests.support.geo_seed_helpers import (
    LAT_LON_BINDING,
    LAT_LON_PROPERTIES,
    create_facility_type,
)

pytestmark = pytest.mark.unit


def _facility(
    session: Session,
    project: Project,
    *,
    entity_type: str = "facility",
    lat: object = 43.07,
    lon: object = -89.4,
    name: str = "Plant",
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


def _position(session: Session, entity_id: uuid.UUID) -> EntityGeoPosition | None:
    return session.scalars(
        select(EntityGeoPosition).where(col(EntityGeoPosition.entity_id) == entity_id)
    ).one_or_none()


def _bind(session: Session, project: Project, name: str = "facility") -> EntityTypeDefinition:
    return create_facility_type(session, project, name=name)


def _lat_lon_binding() -> GeoBinding:
    """The parsed form of ``LAT_LON_BINDING``, which the seed helper stores.

    Built from the shared constant rather than repeating its property names, so
    the seeded type and the binding these tests place with cannot drift apart.
    """

    return GeoBinding(**LAT_LON_BINDING)


# --- resolution -------------------------------------------------------------


def test_resolution_never_invents_a_coordinate() -> None:
    binding = _lat_lon_binding()

    placed = resolve_entity_placement({"latitude": 43.07, "longitude": -89.4}, binding)
    assert (placed.status, placed.lon, placed.lat) == ("placed", -89.4, 43.07)

    # The exact failure a lenient number parser produces: "43.07, -89.40" must
    # NOT silently become latitude 43.07 with a lost longitude axis.
    pair = resolve_entity_placement({"latitude": "43.07, -89.40", "longitude": "-89.4"}, binding)
    assert (pair.status, pair.reason) == ("unparsed", "non_numeric")

    thousands = resolve_entity_placement({"latitude": "43.07", "longitude": "-89,401"}, binding)
    assert (thousands.status, thousands.reason) == ("unparsed", "non_numeric")

    out_of_range = resolve_entity_placement({"latitude": 91, "longitude": 0}, binding)
    assert (out_of_range.status, out_of_range.reason) == ("out_of_range", "latitude_range")
    assert out_of_range.lat is None and out_of_range.lon is None

    missing = resolve_entity_placement({"longitude": 0}, binding)
    assert (missing.status, missing.reason) == ("missing", "missing_property")


def test_resolution_uses_a_point_inside_the_geometry() -> None:
    binding = GeoBinding(kind="wkt", geometry_property="footprint")
    # A C-shaped polygon: the centroid falls in the notch, outside the shape.
    crescent = "POLYGON ((0 0, 3 0, 3 1, 1 1, 1 2, 3 2, 3 3, 0 3, 0 0))"
    placement = resolve_entity_placement({"footprint": crescent}, binding)
    assert placement.status == "placed"
    assert placement.envelope == (0.0, 0.0, 3.0, 3.0)

    from shapely import from_wkt

    assert from_wkt(crescent).contains(from_wkt(f"POINT ({placement.lon} {placement.lat})"))

    empty = resolve_entity_placement({"footprint": "POLYGON EMPTY"}, binding)
    assert (empty.status, empty.reason) == ("unparsed", "geometry_empty")


# --- declaring a binding ----------------------------------------------------


def test_declaring_a_binding_places_the_types_existing_entities(
    db_session: Session, project: Project
) -> None:
    # ``Entity.entity_type`` is a free-form column, so entities exist under the
    # name before any definition does.
    placed = _facility(db_session, project)
    unparseable = _facility(db_session, project, lat="north", name="Bad Plant")
    other = _facility(db_session, project, entity_type="office", name="HQ")

    _bind(db_session, project)
    db_session.flush()

    assert _position(db_session, placed.id).placement_status == "placed"
    bad = _position(db_session, unparseable.id)
    assert (bad.placement_status, bad.placement_reason) == ("unparsed", "non_numeric")
    assert _position(db_session, other.id) is None


def test_clearing_a_binding_takes_the_type_off_the_map(
    db_session: Session, project: Project
) -> None:
    entity = _facility(db_session, project)
    row = _bind(db_session, project)
    db_session.flush()
    assert _position(db_session, entity.id) is not None

    update_type_definition(db_session, type_id=row.id, clear_fields={"geo_binding"})
    db_session.flush()
    assert _position(db_session, entity.id) is None


def test_deleting_the_type_takes_its_entities_off_the_map(
    db_session: Session, project: Project
) -> None:
    entity = _facility(db_session, project)
    row = _bind(db_session, project)
    db_session.flush()

    delete_type_definition(db_session, row.id)
    db_session.flush()
    assert _position(db_session, entity.id) is None


def test_a_binding_naming_a_property_the_type_lost_is_rejected(
    db_session: Session, project: Project
) -> None:
    row = _bind(db_session, project)
    db_session.flush()
    with pytest.raises(InvalidPropertyError):
        update_type_definition(
            db_session,
            type_id=row.id,
            properties=[{"name": "lat", "type": "number"}, {"name": "longitude", "type": "number"}],
        )


def test_a_no_op_resave_does_not_touch_placement_rows(
    db_session: Session, project: Project
) -> None:
    entity = _facility(db_session, project)
    row = _bind(db_session, project)
    db_session.flush()
    before = _position(db_session, entity.id).updated_at

    # srid is not material: it is pinned to 4326, so it cannot change placement.
    update_type_definition(
        db_session, type_id=row.id, geo_binding={**LAT_LON_BINDING, "srid": 4326}
    )
    db_session.flush()
    assert _position(db_session, entity.id).updated_at == before


def test_a_type_too_large_to_place_in_a_request_refuses_the_write(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    _facility(db_session, project)
    _facility(db_session, project, name="Plant 2")
    monkeypatch.setattr("backend.modules.ontology.geo.writer.GEO_INLINE_PLACEMENT_LIMIT", 1)
    with pytest.raises(GeoPlacementTooLargeError) as excinfo:
        _bind(db_session, project)
    assert "backfill_entity_geo_positions" in str(excinfo.value)


def test_the_inline_limit_is_a_real_bound() -> None:
    assert GEO_INLINE_PLACEMENT_LIMIT > 0


# --- writers that bypass property-value sync --------------------------------


def test_reclassifying_into_and_out_of_a_bound_type_moves_placement(
    db_session: Session, project: Project
) -> None:
    create_type_definition(
        session=db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="site",
        display_name="Site",
        properties=list(LAT_LON_PROPERTIES),
    )
    create_type_definition(
        session=db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="facility",
        display_name="Facility",
        properties=list(LAT_LON_PROPERTIES),
        parent_type="site",
        geo_binding=dict(LAT_LON_BINDING),
    )
    db_session.flush()
    entity = _facility(db_session, project, entity_type="site", name="Facility Alpha")
    db_session.flush()
    assert _position(db_session, entity.id) is None

    reclassify(db_session, project, "site", apply=True)
    db_session.flush()
    db_session.refresh(entity)
    assert entity.entity_type == "facility"
    assert _position(db_session, entity.id).placement_status == "placed"

    reclassify(db_session, project, "site", down=True, apply=True)
    db_session.flush()
    db_session.refresh(entity)
    assert entity.entity_type == "site"
    assert _position(db_session, entity.id) is None


def test_renaming_a_bound_property_carries_the_binding_and_re_places(
    db_session: Session, project: Project
) -> None:
    entity = _facility(db_session, project)
    row = _bind(db_session, project)
    db_session.flush()

    rename_entity_type_property(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        type_name="facility",
        old_property="latitude",
        new_property="lat_deg",
    )
    db_session.flush()
    db_session.refresh(row)
    assert row.geo_binding["lat_property"] == "lat_deg"

    position = _position(db_session, entity.id)
    assert position.placement_status == "placed"
    assert position.source_property_names == {"lat": "lat_deg", "lon": "longitude"}


def test_archiving_an_entity_removes_its_placement(db_session: Session, project: Project) -> None:
    entity = _facility(db_session, project)
    _bind(db_session, project)
    db_session.flush()
    assert _position(db_session, entity.id) is not None

    from backend.models.base import utcnow

    entity.archived_at = utcnow()
    sync_entity_property_values(db_session, entity)
    db_session.flush()
    assert _position(db_session, entity.id) is None


def test_correcting_a_coordinate_moves_the_placement(db_session: Session, project: Project) -> None:
    entity = _facility(db_session, project)
    _bind(db_session, project)
    db_session.flush()

    entity.properties = {"latitude": 47.6, "longitude": -122.3}
    sync_entity_property_values(db_session, entity)
    db_session.flush()
    position = _position(db_session, entity.id)
    assert (position.lat, position.lon) == (47.6, -122.3)


# --- branches ---------------------------------------------------------------


def _branch(session: Session, project: Project) -> ProjectBranch:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"branch-{uuid.uuid4().hex[:8]}",
    )
    session.add(branch)
    session.flush()
    return branch


def test_over_cap_on_a_branch_names_a_route_that_works_from_a_branch(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The refusal must not send a branch caller to a script that skips them.

    ``backfill_entity_geo_positions`` pins ``project_branch_id IS NULL``, so a
    branch caller who followed it would run a script that reports success
    having placed nothing where they are standing. The resumable path is
    branch-scoped, so it is what the message names.
    """

    branch = _branch(db_session, project)
    monkeypatch.setattr("backend.modules.ontology.geo.writer.GEO_INLINE_PLACEMENT_LIMIT", 1)
    with project_branch_scope(branch.id):
        _facility(db_session, project)
        _facility(db_session, project, name="Plant 2")
        with pytest.raises(GeoPlacementTooLargeError) as excinfo:
            _bind(db_session, project)
    message = str(excinfo.value)
    assert "defer_geo_placement=true" in message
    assert "place_entity_type_geometry" in message


def test_a_branch_working_copy_keeps_its_position(db_session: Session, project: Project) -> None:
    entity = _facility(db_session, project)
    _bind(db_session, project)
    db_session.flush()
    branch = _branch(db_session, project)
    db_session.commit()

    with project_branch_scope(branch.id):
        working = ensure_working_copy(
            db_session,
            entity,
            resource_kind="entity",
            display_name=entity.canonical_name,
        )
        db_session.flush()
        assert working.id != entity.id
        # Without the clone this is None and the facility vanishes from the
        # branch's map the moment anyone edits it.
        position = _position(db_session, working.id)
        assert position is not None
        assert position.project_branch_id == branch.id
        assert (position.lat, position.lon) == (43.07, -89.4)


def test_branch_placement_does_not_leak_into_main(db_session: Session, project: Project) -> None:
    entity = _facility(db_session, project)
    _bind(db_session, project)
    db_session.flush()
    branch = _branch(db_session, project)
    db_session.commit()

    with project_branch_scope(branch.id):
        working = ensure_working_copy(
            db_session,
            entity,
            resource_kind="entity",
            display_name=entity.canonical_name,
        )
        working.properties = {"latitude": 0.5, "longitude": 0.5}
        sync_entity_property_values(db_session, working)
        db_session.flush()
        assert _position(db_session, working.id).lat == 0.5

    db_session.expire_all()
    main_position = _position(db_session, entity.id)
    assert main_position.lat == 43.07
    assert main_position.project_branch_id is None


def test_a_binding_declared_in_a_branch_resolves_against_the_branch(
    db_session: Session, project: Project
) -> None:
    entity = _facility(db_session, project)
    db_session.commit()
    branch = _branch(db_session, project)
    db_session.commit()

    with project_branch_scope(branch.id):
        row = _bind(db_session, project)
        db_session.flush()
        assert row.project_branch_id == branch.id
        assert set(
            geo_bindings_for_project(db_session, project_id=project.id, tenant_id=project.tenant_id)
        ) == {"facility"}
        branch_position = _position(db_session, entity.id)
        assert branch_position is not None
        assert branch_position.project_branch_id == branch.id

    db_session.expire_all()
    # Main never declared the binding, so Main has no placement for it.
    assert _position(db_session, entity.id) is None
    assert (
        geo_bindings_for_project(db_session, project_id=project.id, tenant_id=project.tenant_id)
        == {}
    )


def test_merging_a_binding_removal_leaves_sibling_branch_placements(
    db_session: Session, project: Project
) -> None:
    """A merge unbinds a type on Main. Every other branch keeps its map.

    The bulk-DML guard supplies a branch predicate for ordinary writes, but it
    stands down the moment a session carries ``allow_project_branch_promotion``
    -- which is exactly what a branch merge sets before promoting a cleared
    ``geo_binding`` at Main scope. Without an explicit predicate the DELETE
    matches on ``entity_id`` alone and silently empties the placements of every
    branch that was not part of the merge.
    """

    entity = _facility(db_session, project)
    _bind(db_session, project)
    db_session.flush()
    sibling = _branch(db_session, project)
    db_session.commit()

    with project_branch_scope(sibling.id):
        # A branch places MAIN's entities under its own scope, so it owns a
        # placement row for the SAME entity id that Main's row points at.
        place_entities_for_type(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="facility",
            binding=GeoBinding(
                kind="lat_lon",
                lat_property="latitude",
                lon_property="longitude",
            ),
        )
        db_session.flush()
        assert _position(db_session, entity.id).project_branch_id == sibling.id

    db_session.info["allow_project_branch_promotion"] = True
    try:
        with main_branch_scope_for_promotion(db_session):
            unplace_entities_for_type(
                db_session,
                project_id=project.id,
                tenant_id=project.tenant_id,
                entity_type="facility",
            )
            db_session.flush()
    finally:
        db_session.info.pop("allow_project_branch_promotion", None)

    # Raw SQL: an ORM read of an EXACT_BRANCH_SCOPE_TABLES row cannot see
    # another branch's row from Main, which is the whole point.
    rows = db_session.execute(
        text("SELECT project_branch_id FROM entity_geo_positions WHERE entity_id = :entity_id"),
        {"entity_id": entity.id},
    ).all()
    assert [row[0] for row in rows] == [sibling.id]


def test_place_entities_for_type_is_idempotent(db_session: Session, project: Project) -> None:
    entity = _facility(db_session, project)
    _bind(db_session, project)
    db_session.flush()
    binding = _lat_lon_binding()
    assert (
        place_entities_for_type(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="facility",
            binding=binding,
        )
        == 0
    )
    assert _position(db_session, entity.id) is not None


# --- resumable placement ----------------------------------------------------


def test_paginated_placement_walks_a_type_to_completion(
    db_session: Session, project: Project
) -> None:
    """The resumable path places everything, one bounded slice at a time.

    This is the route for types above the inline cap, so the assertion that
    matters is that looping it leaves NO entity unplaced -- a paginated pass
    that quietly stops short is the silently-short map the cap exists to
    prevent.
    """

    entities = [_facility(db_session, project, name=f"Plant {index}") for index in range(7)]
    binding = _lat_lon_binding()

    cursor = None
    pages = 0
    while True:
        page = place_entity_type_page(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="facility",
            binding=binding,
            after_id=cursor,
            limit=2,
        )
        pages += 1
        if page.done:
            break
        cursor = page.next_after_id
        assert cursor is not None
        assert pages < 20, "cursor failed to advance"

    assert pages > 1, "limit=2 over 7 entities must take several calls"
    for entity in entities:
        assert _position(db_session, entity.id) is not None


def test_paginated_placement_is_idempotent_on_replay(
    db_session: Session, project: Project
) -> None:
    """Re-running a slice that already landed changes nothing.

    This is what makes a bare cursor safe without a run row tracking state: a
    caller that loses its place may restart and pay only the work.
    """

    _facility(db_session, project)
    binding = _lat_lon_binding()
    first = place_entity_type_page(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="facility",
        binding=binding,
    )
    assert first.done is True
    assert first.changed == 1

    replay = place_entity_type_page(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="facility",
        binding=binding,
    )
    assert replay.done is True
    assert replay.placed == 1
    # Visited again, wrote nothing: the upsert's own WHERE dropped it.
    assert replay.changed == 0


def test_paginated_placement_reaches_entities_inside_a_branch(
    db_session: Session, project: Project
) -> None:
    """The branch case the ops backfill deliberately does not serve.

    ``backfill_entity_geo_positions`` pins ``project_branch_id IS NULL``, so
    before this path a type above the cap could not be put on the map from
    inside a branch at all.
    """

    branch = _branch(db_session, project)
    binding = _lat_lon_binding()
    with project_branch_scope(branch.id):
        entity = _facility(db_session, project)
        page = place_entity_type_page(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="facility",
            binding=binding,
        )
        assert page.done is True
        assert page.placed == 1
        assert _position(db_session, entity.id) is not None


def test_deferring_placement_saves_the_binding_without_placing(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The only way past the inline cap, and it must not place as a side effect.

    If this placed anything it would defeat its own purpose: the caller asked
    to own the pass precisely because doing it here is what times out.
    """

    entity = _facility(db_session, project)
    _facility(db_session, project, name="Plant 2")
    monkeypatch.setattr("backend.modules.ontology.geo.writer.GEO_INLINE_PLACEMENT_LIMIT", 1)

    row = create_type_definition(
        session=db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="facility",
        display_name="Facility",
        properties=list(LAT_LON_PROPERTIES),
        geo_binding=dict(LAT_LON_BINDING),
        defer_geo_placement=True,
    )
    assert row.geo_binding == LAT_LON_BINDING
    assert _position(db_session, entity.id) is None

    # And the deferred promise can then be kept.
    page = place_entity_type_page(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="facility",
        binding=_lat_lon_binding(),
    )
    assert page.done is True
    assert _position(db_session, entity.id) is not None


def test_unbinding_is_never_deferred(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Clearing a binding must unplace immediately even when deferring.

    A deferred UNbind would leave rows rendering under a binding the operator
    deleted, and no placement report excuses that -- the map would simply be
    showing something that is no longer declared.
    """

    entity = _facility(db_session, project)
    row = _bind(db_session, project)
    assert _position(db_session, entity.id) is not None

    monkeypatch.setattr("backend.modules.ontology.geo.writer.GEO_INLINE_PLACEMENT_LIMIT", 1)
    update_type_definition(
        db_session,
        type_id=row.id,
        geo_binding={},
        defer_geo_placement=True,
    )
    assert _position(db_session, entity.id) is None
