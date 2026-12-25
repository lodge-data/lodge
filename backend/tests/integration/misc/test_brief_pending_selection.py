"""The worker may stop at its batch limit without sorting every pending card."""

from datetime import datetime, timezone

import pytest
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.modules.ontology.insights.refresh import (
    BATCH_SIZE,
    Freshness,
    configured_types,
    pending_batch_query,
)
from backend.tests.integration.ontology.test_entity_brief_refresh import _declare
from backend.tests.integration.ontology.test_relationship_window_walk_fallback import _entity

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def _nodes(node):
    yield node
    for child in node.get("Plans", []):
        yield from _nodes(child)


def test_pending_limit_precedes_any_batch_ordering(db_session: Session, project: Project):
    for index in range(BATCH_SIZE + 30):
        _entity(db_session, project, "person", f"Pending person {index}")
    _declare(db_session, project, {})
    configured = configured_types(db_session, project)[0]
    statement = pending_batch_query(
        project, configured, Freshness("unbuilt", datetime.now(timezone.utc))
    )
    connection = db_session.connection()
    compiled = statement.compile(
        dialect=connection.dialect, compile_kwargs={"render_postcompile": True}
    )
    plan = connection.exec_driver_sql(
        "EXPLAIN (ANALYZE, FORMAT JSON) " + str(compiled), compiled.params
    ).scalar_one()[0]["Plan"]
    candidates = next(
        node for node in _nodes(plan) if node.get("Subplan Name") == "CTE pending_briefs"
    )
    assert candidates["Node Type"] == "Limit"
    assert candidates["Actual Rows"] == BATCH_SIZE
    assert not any("Sort" in node["Node Type"] for node in _nodes(candidates)), (
        "The candidate limit must not wait for an ordering of the entire pending set"
    )
