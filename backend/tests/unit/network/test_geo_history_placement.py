"""A type that keeps its coordinates as dated observations still places.

Clusters, heat, labels, the map key and the placement report all read placed
entities, whatever the replay clock says. An entity whose latitude and
longitude live in its location history rather than its property bag must
therefore get a placement row at its latest known place -- and lose it, or
never gain it, only for reasons the operator can act on.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_geo_positions import (
    PLACEMENT_REASON_NO_LOCATION_HISTORY,
    PLACEMENT_STATUS_MISSING,
    PLACEMENT_STATUS_PLACED,
    EntityGeoPosition,
)
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.projects.projects import Project
from backend.modules.ontology.entity_types.crud import (
    create_type_definition,
    update_type_definition,
)
from backend.modules.ontology.geo import history_positions
from backend.modules.ontology.geo.bindings import GeoBinding
from backend.modules.ontology.geo.history_placement import place_entities_from_history
from backend.modules.ontology.geo.writer import (
    place_entities_for_type,
    sync_geo_positions_for_entities,
)
from backend.modules.ontology.property_values.service import sync_entity_property_values
from backend.modules.ontology.timeseries.observations import (
    insert_entity_timeseries_observation,
)

pytestmark = pytest.mark.unit
UTC = timezone.utc
TRACK_BINDING = {
    "kind": "lat_lon_series",
    "lat_property": "location_latitude",
    "lon_property": "location_longitude",
}
STATIC_BINDING = {
    "kind": "lat_lon",
    "lat_property": "location_latitude",
    "lon_property": "location_longitude",
}
PROPERTIES = [
    {"name": "location_latitude", "type": "number", "temporal": False},
    {"name": "location_longitude", "type": "number", "temporal": False},
]


def _person_type(session: Session, project: Project, *, track: bool = True) -> EntityTypeDefinition:
    row = create_type_definition(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="person",
        display_name="Person",
        properties=PROPERTIES,
        geo_binding=dict(STATIC_BINDING),
        geo_track_binding=dict(TRACK_BINDING) if track else None,
    )
    session.flush()
    return row


def _person(session: Session, project: Project, name: str, **properties: float) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name=name,
        properties=dict(properties),
    )
    session.add(entity)
    session.flush()
    return entity


def _locate(
    session: Session,
    entity: Entity,
    *,
    lat: float,
    lon: float,
    valid_from: datetime,
    valid_to: datetime | None = None,
) -> None:
    for property_name, value in (("location_latitude", lat), ("location_longitude", lon)):
        insert_entity_timeseries_observation(
            session,
            entity=entity,
            property_name=property_name,
            observed_at=datetime(2026, 9, 1, tzinfo=UTC),
            valid_from=valid_from,
            valid_to=valid_to,
            value=value,
            value_type="number",
            evidence="Geocoded from the attributed location observation.",
            source_locator={"node_key": "geocode_locations"},
            actor_id=None,
        )
    session.flush()


def _place(session: Session, project: Project) -> None:
    place_entities_for_type(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="person",
        binding=GeoBinding(**STATIC_BINDING),
    )


def _position(session: Session, entity_id: uuid.UUID) -> EntityGeoPosition | None:
    return session.scalars(
        select(EntityGeoPosition).where(col(EntityGeoPosition.entity_id) == entity_id)
    ).one_or_none()


def test_a_type_pass_places_each_person_at_their_latest_known_place(
    db_session: Session, project: Project
) -> None:
    _person_type(db_session, project)
    ada = _person(db_session, project, "Ada")
    _locate(
        db_session,
        ada,
        lat=43.0731,
        lon=-89.4012,
        valid_from=datetime(2010, 1, 1, tzinfo=UTC),
        valid_to=datetime(2017, 12, 31, tzinfo=UTC),
    )
    _locate(db_session, ada, lat=41.8781, lon=-87.6298, valid_from=datetime(2022, 1, 1, tzinfo=UTC))
    # A stay that has not started yet is not a place they have been.
    _locate(
        db_session, ada, lat=45.5152, lon=-122.6784, valid_from=datetime(2099, 1, 1, tzinfo=UTC)
    )
    grace = _person(db_session, project, "Grace")

    _place(db_session, project)

    placed = _position(db_session, ada.id)
    assert placed is not None
    assert placed.placement_status == PLACEMENT_STATUS_PLACED
    assert (placed.lat, placed.lon) == (41.8781, -87.6298)
    nowhere = _position(db_session, grace.id)
    assert nowhere is not None
    assert nowhere.placement_status == PLACEMENT_STATUS_MISSING
    assert nowhere.placement_reason == PLACEMENT_REASON_NO_LOCATION_HISTORY


def test_a_value_written_on_the_entity_wins_over_its_history(
    db_session: Session, project: Project
) -> None:
    _person_type(db_session, project)
    ada = _person(db_session, project, "Ada", location_latitude=30.0, location_longitude=-90.0)
    _locate(db_session, ada, lat=43.0731, lon=-89.4012, valid_from=datetime(2022, 1, 1, tzinfo=UTC))

    _place(db_session, project)

    placed = _position(db_session, ada.id)
    assert placed is not None and (placed.lat, placed.lon) == (30.0, -90.0)


def test_recording_a_location_places_the_entity_at_once(
    db_session: Session, project: Project
) -> None:
    _person_type(db_session, project)
    ada = _person(db_session, project, "Ada")
    assert _position(db_session, ada.id) is None

    _locate(db_session, ada, lat=43.0731, lon=-89.4012, valid_from=datetime(2022, 1, 1, tzinfo=UTC))
    changed = place_entities_from_history(db_session, [ada], property_names=["location_latitude"])

    assert changed == 1
    placed = _position(db_session, ada.id)
    assert placed is not None and placed.placement_status == PLACEMENT_STATUS_PLACED
    assert (placed.lat, placed.lon) == (43.0731, -89.4012)


def test_declaring_location_history_on_a_bound_type_places_its_entities(
    db_session: Session, project: Project
) -> None:
    row = _person_type(db_session, project, track=False)
    ada = _person(db_session, project, "Ada")
    _locate(db_session, ada, lat=43.0731, lon=-89.4012, valid_from=datetime(2022, 1, 1, tzinfo=UTC))
    _place(db_session, project)
    before = _position(db_session, ada.id)
    assert before is not None and before.placement_reason == "missing_property"

    update_type_definition(db_session, type_id=row.id, geo_track_binding=dict(TRACK_BINDING))

    # The pass writes through an upsert; the identity map still holds the row.
    db_session.expire_all()
    after = _position(db_session, ada.id)
    assert after is not None and after.placement_status == PLACEMENT_STATUS_PLACED


def test_a_write_to_another_property_does_not_touch_placement(
    db_session: Session, project: Project
) -> None:
    _person_type(db_session, project)
    ada = _person(db_session, project, "Ada")
    _locate(db_session, ada, lat=43.0731, lon=-89.4012, valid_from=datetime(2022, 1, 1, tzinfo=UTC))

    assert place_entities_from_history(db_session, [ada], property_names=["occupation"]) == 0
    assert _position(db_session, ada.id) is None


def test_history_kept_in_a_datatable_keeps_the_property_reason(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The static read covers native observations only; an entity whose track
    # lives in a DataTable must not be told it has no location on record.
    _person_type(db_session, project)
    ada = _person(db_session, project, "Ada")
    monkeypatch.setattr(
        history_positions,
        "datatable_backed_entity_ids",
        lambda *_args, **_kwargs: {ada.id},
    )
    changed = sync_geo_positions_for_entities(
        db_session,
        [ada],
        bindings_by_type={"person": GeoBinding(**STATIC_BINDING)},
    )
    assert changed == 1
    row = _position(db_session, ada.id)
    assert row is not None and row.placement_reason == "missing_property"


def test_a_property_sync_keeps_a_person_at_their_history_place(
    db_session: Session, project: Project
) -> None:
    """A property sync must not overwrite a history-derived place."""
    _person_type(db_session, project)
    ada = _person(db_session, project, "Ada", occupation="Coordinator")
    _locate(db_session, ada, lat=43.0731, lon=-89.4012, valid_from=datetime(2022, 1, 1, tzinfo=UTC))
    _place(db_session, project)
    db_session.expire_all()

    sync_entity_property_values(db_session, ada)
    db_session.expire_all()

    kept = _position(db_session, ada.id)
    assert kept is not None and kept.placement_status == PLACEMENT_STATUS_PLACED
    assert (kept.lat, kept.lon) == (43.0731, -89.4012)


def test_a_no_op_track_binding_resave_does_not_re_place(
    db_session: Session, project: Project
) -> None:
    row = _person_type(db_session, project)
    ada = _person(db_session, project, "Ada")
    _locate(db_session, ada, lat=43.0731, lon=-89.4012, valid_from=datetime(2022, 1, 1, tzinfo=UTC))
    _place(db_session, project)
    db_session.expire_all()
    before = _position(db_session, ada.id)
    assert before is not None
    stamp = before.updated_at

    update_type_definition(db_session, type_id=row.id, geo_track_binding=dict(TRACK_BINDING))
    db_session.expire_all()
    after = _position(db_session, ada.id)
    assert after is not None and after.updated_at == stamp
