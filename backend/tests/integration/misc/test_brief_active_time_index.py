"""A nearby card excludes historical feeds through indexed time ranges."""

import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import event, insert, text
from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.ontology.entity_types.time_binding import TimeBinding
from backend.modules.ontology.geo.bindings import GeoBinding
from backend.modules.ontology.insights.nearby import nearby_active


def test_nearby_reads_only_current_candidates_from_a_large_history(
    db_session: Session,
    owner_engine,
    project: Project,
    record_property,
) -> None:
    if not db_session.scalar(
        text("SELECT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'postgis')")
    ):
        pytest.skip("The geographic query-plan check requires PostGIS")
    now = datetime(2026, 1, 15, tzinfo=timezone.utc)
    subject = uuid.uuid4()
    geometry = {"type": "Point", "coordinates": [10, 45]}
    rows = [
        dict(
            id=uuid.uuid4(),
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="timed_place",
            canonical_name=f"History {i}",
            properties={"geometry": geometry},
            valid_from=now - timedelta(days=400),
            valid_to=now - timedelta(days=300) if i % 2 else None,
        )
        for i in range(12_000)
    ]

    def current(name, start, end, **extra):
        row = dict(
            id=uuid.uuid4(),
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="timed_place",
            canonical_name=name,
            properties={"geometry": geometry},
            valid_from=start,
            valid_to=end,
        )
        return {**row, **extra}

    rows.extend(
        [
            current("Ongoing interval", now - timedelta(days=90), now + timedelta(days=1)),
            current("Recent open start", now - timedelta(days=1), None),
            current("Ended at boundary", now - timedelta(days=2), now),
            current("Open start at boundary", now - timedelta(days=14), None),
            current("Timeless", None, None),
            current("Archived", now - timedelta(days=1), None, archived_at=now),
        ]
    )
    db_session.execute(insert(Entity), rows)
    db_session.commit()
    # ANALYZE must see this fixture's uncommitted history. Use the schema
    # owner's privilege only for statistics, then restore the runtime role.
    runtime_role = db_session.scalar(text("SELECT current_user"))
    schema_owner = db_session.scalar(text("SELECT session_user"))
    quote = owner_engine.dialect.identifier_preparer.quote
    db_session.execute(text("SET LOCAL ROLE " + quote(schema_owner)))
    try:
        db_session.execute(text("ANALYZE entities"))
    finally:
        db_session.execute(text("SET LOCAL ROLE " + quote(runtime_role)))
    assert db_session.scalar(text("SELECT current_user")) == runtime_role
    calls = []

    def capture(_conn, _cursor, statement, parameters, _context, _many):
        if "ST_DWithin(me.g, placed.g" in statement:
            calls.append((statement, parameters))

    bind = db_session.get_bind()
    event.listen(bind, "before_cursor_execute", capture)
    try:
        result = nearby_active(
            db_session,
            entity_id=subject,
            project_id=project.id,
            tenant_id=project.tenant_id,
            subject_binding=GeoBinding(kind="geojson", geometry_property="geometry"),
            subject_properties={"geometry": geometry},
            geo_bindings={"timed_place": GeoBinding(kind="geojson", geometry_property="geometry")},
            time_bindings={
                "timed_place": TimeBinding(valid_from_property="starts", valid_to_property="ends")
            },
            now=now,
        )
    finally:
        event.remove(bind, "before_cursor_execute", capture)
    assert result["available"], "This geographic query gate requires PostGIS"
    assert {row["name"] for row in result["active"]} == {"Ongoing interval", "Recent open start"}
    assert result["total"] == 2
    assert len(calls) == 1
    statement, parameters = calls[0]
    with db_session.connection().connection.cursor() as cursor:
        cursor.execute("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + statement, parameters)
        plan = cursor.fetchone()[0][0]["Plan"]

    def nodes(node):
        yield node
        for child in node.get("Plans", []):
            yield from nodes(child)

    scans = list(nodes(plan))
    indexes = {row.get("Index Name") for row in scans if row.get("Index Name")}
    filtered = sum(
        row.get("Rows Removed by Filter", 0)
        for row in scans
        if row.get("Relation Name") == "entities"
    )
    record_property("nearby_plan", json.dumps(plan))
    record_property("discarded_history_rows", filtered)
    record_property("runtime_role", runtime_role)
    assert "ix_entities_active_type_valid_time" in indexes, indexes
    assert filtered < 20, f"Discarded {filtered} rows; indexes: {indexes}"
