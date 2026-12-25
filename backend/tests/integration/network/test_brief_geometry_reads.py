"""Nearby cards parse positions once and preserve missing/invalid geometry behavior."""

import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import event, text

from backend.models.knowledge.entities import Entity
from backend.modules.ontology.entity_types.time_binding import TimeBinding
from backend.modules.ontology.geo.bindings import GeoBinding
from backend.modules.ontology.insights.nearby import nearby_active

CASES = [
    (
        GeoBinding(kind="geojson", geometry_property="geometry"),
        {"geometry": {"type": "Point", "coordinates": [10, 45]}},
        {"geometry": {"type": "Point", "coordinates": [30, 45]}},
        {"geometry": "invalid"},
        "st_geomfromgeojson",
    ),
    (
        GeoBinding(kind="geojson", geometry_property="geometry"),
        {"geometry": json.dumps({"type": "Point", "coordinates": [10, 45, 100]})},
        {"geometry": json.dumps({"type": "Point", "coordinates": [30, 45, 100]})},
        {"geometry": "invalid"},
        "st_geomfromgeojson",
    ),
    (
        GeoBinding(kind="wkt", geometry_property="geometry"),
        {"geometry": "POINT (10 45)"},
        {"geometry": "POINT (30 45)"},
        {"geometry": "invalid"},
        "st_geomfromtext",
    ),
    (
        GeoBinding(kind="lat_lon", lat_property="lat", lon_property="lon"),
        {"lat": 45, "lon": 10},
        {"lat": 45, "lon": 30},
        {"lat": "invalid", "lon": 10},
        "st_makepoint",
    ),
]


def _read(session, project, binding, subject, now):
    return nearby_active(
        session,
        entity_id=uuid.uuid4(),
        project_id=project.id,
        tenant_id=project.tenant_id,
        subject_binding=binding,
        subject_properties=subject,
        geo_bindings={"timed_place": binding},
        time_bindings={"timed_place": TimeBinding(valid_from_property="starts")},
        now=now,
    )


@pytest.mark.parametrize("binding,near,far,invalid,parser", CASES)
def test_nearby_parses_each_candidate_once_and_excludes_missing_positions(
    db_session,
    project,
    record_property,
    binding,
    near,
    far,
    invalid,
    parser,
):
    if not db_session.scalar(
        text("SELECT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'postgis')")
    ):
        pytest.skip("The geographic query-plan check requires PostGIS")
    now = datetime(2026, 1, 15, tzinfo=timezone.utc)
    for name, properties in [
        ("Near", near),
        ("Far", far),
        ("Missing", {}),
        ("Null", {key: None for key in near}),
    ]:
        db_session.add(
            Entity(
                id=uuid.uuid4(),
                project_id=project.id,
                tenant_id=project.tenant_id,
                entity_type="timed_place",
                canonical_name=name,
                properties=properties,
                valid_from=now - timedelta(days=1),
            )
        )
    db_session.flush()
    calls = []

    def capture(_conn, _cursor, statement, parameters, _context, _many):
        if "ST_DWithin(me.g, placed.g" in statement:
            calls.append((statement, parameters))

    engine = db_session.get_bind()
    event.listen(engine, "before_cursor_execute", capture)
    try:
        result = _read(db_session, project, binding, near, now)
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    assert result["available"]
    assert result["total"] == 1
    assert [row["name"] for row in result["active"]] == ["Near"]
    statement, parameters = calls[0]
    with db_session.connection().connection.cursor() as cursor:
        cursor.execute("EXPLAIN (FORMAT JSON) " + statement, parameters)
        plan = cursor.fetchone()[0][0]["Plan"]
    filters = []

    def walk(node):
        if "Filter" in node:
            filters.append(node["Filter"].lower())
        for child in node.get("Plans", []):
            walk(child)

    walk(plan)
    record_property("nearby_plan", json.dumps(plan))
    # The subject is a constant; each candidate's parser belongs only to the
    # distance predicate. A separate null check evaluates it a second time.
    assert sum(value.count(parser) for value in filters) == 1, filters

    # A malformed position keeps the existing unavailable result and rolls
    # back its savepoint, leaving the caller's transaction usable.
    db_session.add(
        Entity(
            id=uuid.uuid4(),
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="timed_place",
            canonical_name="Invalid",
            properties=invalid,
            valid_from=now - timedelta(days=1),
        )
    )
    db_session.flush()
    result = _read(db_session, project, binding, near, now)
    assert not result["available"]
    assert result["active"] == []
    assert db_session.scalar(text("SELECT 1")) == 1
