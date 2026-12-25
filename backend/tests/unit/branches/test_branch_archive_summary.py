"""Archived overlay summaries count all matches with one bounded-result query."""

import uuid

import pytest
from sqlalchemy import event, insert

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.project_branches import ProjectBranch, ProjectBranchChange
from backend.modules.project_branches.discard import summarize_unsettled_archived_entity_overlays


@pytest.mark.parametrize("count", [0, 1, 10003])
def test_archive_summary_single_scan_complete_count_bounded_examples(db_session, project, count):
    branch = ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name="Archive scan")
    other = ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name="Other scan")
    db_session.add_all([branch, other])
    db_session.flush()
    entities = []
    changes = []
    expected = set()

    def add(
        name,
        entity_branch,
        change_branch,
        archived,
        before,
        after,
        kind="entity",
        change_type="updated",
    ):
        entity_id = uuid.uuid4()
        entities.append(
            dict(
                id=entity_id,
                project_id=project.id,
                tenant_id=project.tenant_id,
                project_branch_id=entity_branch,
                entity_type="person",
                canonical_name=name,
                archived_at=utcnow() if archived else None,
            )
        )
        changes.append(
            dict(
                id=uuid.uuid4(),
                project_id=project.id,
                tenant_id=project.tenant_id,
                branch_id=change_branch,
                resource_kind=kind,
                resource_id=entity_id,
                logical_resource_id=entity_id,
                display_name=name,
                change_type=change_type,
                committed_fingerprint=before,
                after_fingerprint=after,
            )
        )

    for i in range(count):
        # Include both-null, new, changed, and deleted-after-commit cases.
        before, after, change_type = [
            (None, None, "updated"),
            (None, "a", "updated"),
            ("a", "b", "updated"),
            ("a", None, "updated"),
            (None, "a", "deleted"),
        ][i % 5]
        name = f"Unsettled {i}"
        add(name, branch.id, branch.id, True, before, after, change_type=change_type)
        expected.add(name)
    add("Committed", branch.id, branch.id, True, "a", "a")
    add("Live", branch.id, branch.id, False, None, None)
    add("Main", None, branch.id, True, None, None)
    add("Foreign entity", other.id, branch.id, True, None, None)
    add("Foreign change", branch.id, other.id, True, None, None)
    add("Wrong kind", branch.id, branch.id, True, None, None, "relationship")
    connection = db_session.connection()
    connection.execute(insert(Entity.__table__), entities)
    connection.execute(insert(ProjectBranchChange.__table__), changes)
    captured = []

    def capture(_conn, _cursor, sql, params, _context, _many):
        captured.append((sql, params))

    event.listen(connection, "before_cursor_execute", capture)
    try:
        with selected_branch_scope(None):
            actual, examples = summarize_unsettled_archived_entity_overlays(
                db_session, branch=branch
            )
    finally:
        event.remove(connection, "before_cursor_execute", capture)
    assert actual == count
    assert len(examples) == min(5, count)
    assert set(examples) <= expected
    assert len(captured) == 1
    sql, params = captured[0]
    assert "count(*) OVER ()" in sql
    assert "LIMIT" in sql
    plan = connection.exec_driver_sql("EXPLAIN (ANALYZE, FORMAT JSON) " + sql, params).scalar_one()[
        0
    ]
    assert plan["Plan"]["Actual Rows"] == min(5, count)
    print("archive summary", count, "rows", plan["Execution Time"], "ms")

    with selected_branch_scope(None):
        blocked, _ = summarize_unsettled_archived_entity_overlays(
            db_session, branch=branch, retaining_uncommitted=True
        )
    assert blocked == count - (count + 3) // 5
