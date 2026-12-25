"""Bounded graph lookups return fresh, scoped rows through locked point reads."""

import uuid
from datetime import datetime, timezone

from sqlalchemy import event, text

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.modules.ontology.operations.function_graph_entities import graph_entities


def test_graph_lookup_scopes_refreshes_and_locks_requested_ids(db_session, project):
    rows = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="lookup_sample",
            canonical_name=str(i),
            properties={"value": "old"},
            archived_at=datetime.now(timezone.utc) if i == 2 else None,
        )
        for i in range(4)
    ]
    db_session.add_all(rows)
    db_session.flush()
    db_session.execute(
        text("UPDATE entities SET properties='{}'::jsonb WHERE id=:id"), {"id": rows[0].id}
    )
    run = OntologyOperationRun(project_id=project.id, tenant_id=project.tenant_id)
    captured = []
    connection = db_session.connection()

    def capture(_conn, _cursor, statement, parameters, _context, _many):
        if "unnest" in statement and "FOR UPDATE" in statement:
            captured.append((statement, parameters))

    event.listen(connection, "before_cursor_execute", capture)
    try:
        result = graph_entities(db_session, run, {rows[0].id, rows[1].id, rows[2].id, uuid.uuid4()})
    finally:
        event.remove(connection, "before_cursor_execute", capture)
    assert [row.id for row in result] == sorted([rows[0].id, rows[1].id])
    assert next(row for row in result if row.id == rows[0].id).properties == {}
    assert len(captured) == 1
    statement, parameters = captured[0]
    plan = connection.exec_driver_sql("EXPLAIN (FORMAT JSON) " + statement, parameters).scalar_one()

    def nodes(node):
        yield node
        for child in node.get("Plans", []):
            yield from nodes(child)

    query_nodes = list(nodes(plan[0]["Plan"]))
    assert any(node["Node Type"] == "LockRows" for node in query_nodes)
    # The planner must retain the requested-ID join, not flatten it into a
    # project scan whose cost grows with unrelated entities.
    loops = [node for node in query_nodes if node["Node Type"] == "Nested Loop"]
    assert loops
    assert any(node["Node Type"] == "Sort" for node in nodes(loops[0]["Plans"][0]))
    assert graph_entities(db_session, run, set()) == []
    run.project_id = uuid.uuid4()
    assert graph_entities(db_session, run, {rows[0].id}) == []
    run.project_id = project.id
    run.tenant_id = uuid.uuid4()
    assert graph_entities(db_session, run, {rows[0].id}) == []
