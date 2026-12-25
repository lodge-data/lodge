"""Main pages remain bounded while a branch contains newer entity updates."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from backend.core.db.owner_operations import analyze_table
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.entities import Entity
from backend.models.project_branches import ProjectBranch
from backend.modules.assets import AssetKind, list_project_assets

pytestmark = pytest.mark.integration


def test_main_page_skips_branch_churn_without_scanning_it(db_session, project):
    branch = ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name="Rebuild")
    db_session.add(branch)
    db_session.flush()
    stamp = datetime(2025, 1, 1, tzinfo=UTC)
    main_ids = [uuid.uuid4() for _ in range(100)]
    rows = [
        {
            "id": entity_id,
            "project_id": project.id,
            "tenant_id": project.tenant_id,
            "canonical_name": f"Main {index}",
            "entity_type": "person",
            "project_branch_id": None,
            "updated_at": stamp + timedelta(seconds=index),
            "archived_at": None,
        }
        for index, entity_id in enumerate(main_ids)
    ]
    rows.extend(
        {
            **rows[0],
            "id": uuid.uuid4(),
            "canonical_name": f"Branch {index}",
            "project_branch_id": branch.id,
            "updated_at": stamp + timedelta(days=1, seconds=index),
        }
        for index in range(10_000)
    )
    rows.append(
        {
            **rows[0],
            "id": uuid.uuid4(),
            "updated_at": stamp + timedelta(days=2),
            "archived_at": stamp + timedelta(days=2),
        }
    )
    connection = db_session.connection()
    connection.execute(sa.insert(Entity.__table__), rows)
    analyze_table(connection, "entities")
    captured = []

    def capture(_conn, _cursor, statement, parameters, _context, _many):
        if statement.startswith("SELECT workspace_candidates."):
            captured.append((statement, parameters))

    sa.event.listen(connection, "before_cursor_execute", capture)
    try:
        with selected_branch_scope(None):
            assets = list_project_assets(
                db_session,
                project.id,
                kinds=[AssetKind.ENTITY],
                limit=50,
                include_asset_details=False,
            )
    finally:
        sa.event.remove(connection, "before_cursor_execute", capture)
    assert [asset.id for asset in assets] == list(reversed(main_ids))[:50]
    assert len(captured) == 1
    statement, parameters = captured[0]
    plan = connection.exec_driver_sql(
        "EXPLAIN (ANALYZE, FORMAT JSON) " + statement, parameters
    ).scalar_one()[0]["Plan"]

    def nodes(node):
        yield node
        for child in node.get("Plans", []):
            yield from nodes(child)

    scans = [node for node in nodes(plan) if node.get("Relation Name") == "entities"]
    executed = [scan for scan in scans if scan["Actual Loops"] > 0]
    # PostgreSQL may choose an ordered Main index or sort the small Main
    # population from its branch index. Either must skip the 10,000 branch
    # rows; a dormant member arm's unexecuted scan does not read any rows.
    assert executed
    assert all(scan.get("Index Name") for scan in executed), executed
    visited = sum(
        (scan["Actual Rows"] + scan.get("Rows Removed by Filter", 0)) * scan["Actual Loops"]
        for scan in executed
    )
    assert visited <= len(main_ids), executed
