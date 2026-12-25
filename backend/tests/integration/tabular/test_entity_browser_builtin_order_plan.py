"""A built-in entity order reads its index in order instead of sorting the project.

``ix_entities_project_active_mentions`` is ``(project_id, mention_count DESC,
id)``. ``DESC`` there means NULLS FIRST, so an ORDER BY that says ``DESC NULLS
LAST`` cannot use it and every page scans the whole project before a top-N
sort. The built-in sort columns are NOT NULL, so the order omits NULLS LAST
and the first page stops after the rows it returns.
"""

import uuid

import pytest
import sqlalchemy as sa

from backend.core.db.owner_operations import analyze_table
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.entities import Entity
from backend.models.project_branches import ProjectBranch
from backend.modules.ontology.entity_ordering import _BUILTIN_COLUMNS, parse_entity_order
from backend.modules.ontology.entity_visibility import entity_visibility

pytestmark = pytest.mark.integration

_ENTITIES = 5_000
_LIMIT = 50


def _nodes(node):
    yield node
    for child in node.get("Plans", []):
        yield from _nodes(child)


def test_builtin_order_columns_are_not_null():
    for column in _BUILTIN_COLUMNS.values():
        assert Entity.__table__.c[column].nullable is False, column


@pytest.mark.parametrize(
    ("order_by", "index_name"),
    [
        ("mention_count:desc", "ix_entities_project_active_mentions"),
        # Main's own rows have a Main-only index for this order; Main's base
        # arm reads it and never passes a branch row.
        ("updated_at:desc", "ix_entities_main_active_workspace_updated"),
    ],
)
def test_first_page_of_builtin_order_walks_the_index(db_session, project, order_by, index_name):
    rows = [
        {
            "id": uuid.uuid4(),
            "project_id": project.id,
            "tenant_id": project.tenant_id,
            "canonical_name": f"Entity {index}",
            "entity_type": "person",
            "mention_count": index % 97,
            "project_branch_id": None,
            "archived_at": None,
        }
        for index in range(_ENTITIES)
    ]
    connection = db_session.connection()
    connection.execute(sa.insert(Entity.__table__), rows)
    if order_by == "updated_at:desc":
        branch = ProjectBranch(
            project_id=project.id, tenant_id=project.tenant_id, name="Other work"
        )
        db_session.add(branch)
        db_session.flush()
        connection.execute(
            sa.insert(Entity.__table__),
            [{**row, "id": uuid.uuid4(), "project_branch_id": branch.id} for row in rows],
        )
    analyze_table(connection, "entities")
    captured = []

    def capture(_conn, _cursor, statement, parameters, _context, _many):
        if "ORDER BY entity_row." in statement:
            captured.append((statement, parameters))

    order = parse_entity_order(order_by, definitions_by_name={})
    sa.event.listen(connection, "before_cursor_execute", capture)
    try:
        with selected_branch_scope(None):
            page = entity_visibility(
                db_session, project_id=project.id, tenant_id=project.tenant_id
            ).page(order=order, limit=_LIMIT, compact=True)
    finally:
        sa.event.remove(connection, "before_cursor_execute", capture)

    if order.key == "mention_count":
        expected = sorted(rows, key=lambda row: (-row["mention_count"], row["id"]))[:_LIMIT]
        assert [row.entity_id for row in page] == [row["id"] for row in expected]
    assert len(page) == _LIMIT
    assert len(captured) == 1
    statement, parameters = captured[0]
    plan = connection.exec_driver_sql(
        "EXPLAIN (ANALYZE, FORMAT JSON) " + statement, parameters
    ).scalar_one()[0]["Plan"]
    # Main reads its rows as one arm per owner. The merged-member arm is gated
    # on a member existing: here it reads no row, and its sort sorts nothing.
    nodes = [node for node in _nodes(plan) if node.get("Actual Rows", 0) > 0]
    assert not [node for node in nodes if node["Node Type"] in ("Sort", "Incremental Sort")]
    scans = [node for node in nodes if node.get("Relation Name") == "entities"]
    assert [scan.get("Index Name") for scan in scans] == [index_name]
    assert scans[0]["Actual Rows"] < _ENTITIES
