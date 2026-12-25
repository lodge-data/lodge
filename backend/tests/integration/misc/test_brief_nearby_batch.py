"""Batched preparation preserves individual proximity results and error isolation."""

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import event, text

from backend.models.knowledge.entities import Entity
from backend.modules.ontology.entity_types.time_binding import TimeBinding
from backend.modules.ontology.insights.nearby import nearby_active
from backend.modules.ontology.insights.nearby_batch import nearby_active_batch
from backend.tests.integration.network.test_brief_geometry_reads import CASES


@pytest.mark.parametrize("binding,near,far,invalid,parser", CASES)
@pytest.mark.parametrize("malformed", [None, "subject", "candidate"])
def test_batch_matches_independent_reads_including_malformed_geometry(
    db_session, project, binding, near, far, invalid, parser, malformed
):
    now = datetime(2026, 1, 15, tzinfo=timezone.utc)
    has_postgis = db_session.scalar(
        text("SELECT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'postgis')")
    )
    for index, properties in enumerate(
        [near, far, {}] + ([invalid] if malformed == "candidate" else [])
    ):
        db_session.add(
            Entity(
                project_id=project.id,
                tenant_id=project.tenant_id,
                entity_type="timed_place",
                canonical_name=f"Place {index}",
                properties=properties,
                valid_from=now - timedelta(days=1),
            )
        )
    db_session.flush()
    subjects = {
        uuid.uuid4(): (binding, value)
        for value in [near, far, {}, invalid if malformed == "subject" else near]
    }
    common = dict(
        project_id=project.id,
        tenant_id=project.tenant_id,
        geo_bindings={"timed_place": binding},
        time_bindings={"timed_place": TimeBinding(valid_from_property="starts")},
        now=now,
    )
    expected = {
        key: nearby_active(
            db_session,
            entity_id=key,
            subject_binding=value[0],
            subject_properties=value[1],
            **common,
        )
        for key, value in subjects.items()
    }
    statements = []

    def capture(_connection, _cursor, statement, _parameters, _context, _many):
        if "ST_DWithin" in statement:
            statements.append(statement)

    engine = db_session.get_bind()
    event.listen(engine, "before_cursor_execute", capture)
    try:
        result = nearby_active_batch(db_session, subjects=subjects, **common)
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    assert result == expected
    assert db_session.scalar(text("SELECT 1")) == 1
    if has_postgis and malformed is None:
        assert len(statements) == 1
        assert all(value["available"] for value in result.values())
        assert [value["total"] for value in result.values()] == [1, 1, 0, 1]
