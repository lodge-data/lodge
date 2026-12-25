"""Native time-series fields are first-class geographic playback sources."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.ontology.geo.track_bindings import GeoTrackBinding
from backend.modules.ontology.timeseries.observations import (
    insert_entity_timeseries_observation,
)
from backend.modules.ontology.timeseries.track import read_entity_track

pytestmark = pytest.mark.unit
UTC = timezone.utc
START = datetime(2024, 1, 1, tzinfo=UTC)
END = datetime(2026, 12, 31, tzinfo=UTC)
BINDING = GeoTrackBinding(
    kind="lat_lon_series",
    lat_property="location_latitude",
    lon_property="location_longitude",
)


def _person(session: Session, project: Project) -> Entity:
    entity = Entity(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Ada Example",
        properties={},
    )
    session.add(entity)
    session.commit()
    return entity


def _observe(
    session: Session,
    entity: Entity,
    *,
    property_name: str,
    value: float,
    valid_from: datetime | None,
    valid_to: datetime | None = None,
    locator: dict[str, str] | None = None,
) -> None:
    insert_entity_timeseries_observation(
        session,
        entity=entity,
        property_name=property_name,
        observed_at=datetime(2026, 1, 2, tzinfo=UTC),
        valid_from=valid_from,
        valid_to=valid_to,
        value=value,
        value_type="number",
        evidence="Geocoded from the attributed location observation.",
        source_locator=locator,
        actor_id=None,
    )
    session.commit()


def _read(session: Session, project: Project, entity: Entity):
    return read_entity_track(
        session,
        entity_id=entity.id,
        entity_type=entity.entity_type,
        binding=BINDING,
        tenant_id=project.tenant_id,
        project_id=project.id,
        start=START,
        end=END,
        granularity="raw",
    )


def test_native_interval_coordinates_preserve_validity_and_lineage(
    db_session: Session,
    project: Project,
) -> None:
    entity = _person(db_session, project)
    locator = {"asset_id": "source-1", "row": "17"}
    effective = datetime(2025, 1, 1, tzinfo=UTC)
    _observe(
        db_session,
        entity,
        property_name="location_latitude",
        value=43.0731,
        valid_from=effective,
        locator=locator,
    )
    _observe(
        db_session,
        entity,
        property_name="location_longitude",
        value=-89.4012,
        valid_from=effective,
        locator=locator,
    )

    track = _read(db_session, project, entity)

    assert track.status == "ok"
    assert track.point_count == 1
    segment = track.segments[0]
    assert segment.source_kind == "native"
    assert segment.points == []
    assert segment.unpaired_points == 0
    state = segment.validity_points[0]
    assert (state.lat, state.lon) == (43.0731, -89.4012)
    assert state.valid_from == effective
    assert state.valid_to is None
    assert state.source_locator == locator
    assert state.latitude_observation_id != state.longitude_observation_id


def test_native_point_coordinates_are_discrete_fixes(
    db_session: Session,
    project: Project,
) -> None:
    entity = _person(db_session, project)
    locator = {"conversation_id": "conversation-1", "step_id": "step-4"}
    _observe(
        db_session,
        entity,
        property_name="location_latitude",
        value=41.8818,
        valid_from=None,
        locator=locator,
    )
    _observe(
        db_session,
        entity,
        property_name="location_longitude",
        value=-87.6232,
        valid_from=None,
        locator=locator,
    )

    track = _read(db_session, project, entity)

    assert track.status == "ok"
    assert len(track.segments[0].points) == 1
    assert track.segments[0].validity_points == []


def test_ambiguous_native_axis_is_not_manufactured_into_a_coordinate(
    db_session: Session,
    project: Project,
) -> None:
    entity = _person(db_session, project)
    locator = {"asset_id": "source-1", "row": "17"}
    effective = datetime(2025, 1, 1, tzinfo=UTC)
    for latitude in (43.0, 44.0):
        _observe(
            db_session,
            entity,
            property_name="location_latitude",
            value=latitude,
            valid_from=effective,
            locator=locator,
        )
    _observe(
        db_session,
        entity,
        property_name="location_longitude",
        value=-89.0,
        valid_from=effective,
        locator=locator,
    )

    track = _read(db_session, project, entity)

    assert track.status == "ok"
    assert track.point_count == 0
    assert track.segments[0].unpaired_points == 3
    assert track.segments[0].points == []
    assert track.segments[0].validity_points == []


def test_native_history_past_the_budget_is_refused_before_it_is_read(
    db_session: Session,
    project: Project,
) -> None:
    # The window may span a century; the fetch may not grow with it. Past the
    # row cap the reader answers over_budget with no segment, exactly as the
    # DataTable path does, instead of materialising the whole history.
    entity = _person(db_session, project)
    for year in (2024, 2025, 2026):
        for property_name, value in (
            ("location_latitude", 43.0),
            ("location_longitude", -89.0),
        ):
            _observe(
                db_session,
                entity,
                property_name=property_name,
                value=value + year / 10_000,
                valid_from=datetime(year, 1, 1, tzinfo=UTC),
            )
    track = read_entity_track(
        db_session,
        entity_id=entity.id,
        entity_type=entity.entity_type,
        binding=BINDING,
        tenant_id=project.tenant_id,
        project_id=project.id,
        start=START,
        end=END,
        granularity="raw",
        point_budget=1,
    )
    assert track.status == "over_budget"
    assert track.segments == []
    assert track.point_count > track.point_budget
    assert track.suggested_granularity is None
