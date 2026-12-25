"""Type-filtered record pages stay indexed and preserve governed visibility."""

from datetime import UTC, datetime

import pytest
import sqlalchemy as sa

from backend.core.db.owner_operations import analyze_table
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.entities import Entity
from backend.modules.assets import AssetKind, list_project_assets
from backend.modules.assets.workspace_query import SortDirection, SortField
from backend.tests.support.asset_sharing_api import member
from backend.tests.support.guest_access import define_dimension, restrict_entity
from backend.tests.support.main_membership import create_branch, join_main

pytestmark = pytest.mark.integration


@pytest.fixture
def restored_entity_statistics(db_session):
    yield
    # ANALYZE statistics survive transaction rollback. Remove this probe's
    # population before refreshing them so later plan tests see their own data.
    db_session.rollback()
    analyze_table(db_session, "entities")


def _page(session, project, **kwargs):
    return list_project_assets(
        session,
        project.id,
        kinds=[AssetKind.ENTITY],
        entity_types=["selected"],
        sort=SortField.NAME,
        include_asset_details=False,
        **kwargs,
    )


def _nodes(plan):
    yield plan
    for child in plan.get("Plans", []):
        yield from _nodes(child)


def test_type_page_uses_one_entity_read_and_skips_unrelated_types(
    db_session, project, restored_entity_statistics
):
    db_session.execute(
        sa.text("""
            INSERT INTO entities(id, tenant_id, project_id, entity_type, canonical_name,
                                 created_at, updated_at)
            SELECT gen_random_uuid(), :tenant, :project,
                   CASE WHEN i <= 200 THEN 'selected' ELSE 'other' END,
                   'Record ' || lpad(i::text, 5, '0'), now(), now()
            FROM generate_series(1, 20000) i
        """),
        {"tenant": project.tenant_id, "project": project.id},
    )
    connection = db_session.connection()
    analyze_table(connection, "entities")
    captured = []

    def capture(_connection, _cursor, statement, parameters, _context, _many):
        if statement.startswith("SELECT workspace_candidates."):
            captured.append((statement, parameters))

    sa.event.listen(connection, "before_cursor_execute", capture)
    try:
        rows = _page(db_session, project, direction=SortDirection.ASC, offset=50, limit=25)
    finally:
        sa.event.remove(connection, "before_cursor_execute", capture)
    assert [row.name for row in rows] == [f"Record {i:05}" for i in range(51, 76)]
    assert len(captured) == 1
    statement, parameters = captured[0]
    plan = connection.exec_driver_sql(
        "EXPLAIN (ANALYZE, FORMAT JSON) " + statement, parameters
    ).scalar_one()[0]["Plan"]
    scans = [node for node in _nodes(plan) if node.get("Relation Name") == "entities"]
    # Main and its member arm each read their physical entity rows once.
    # A redundant type EXISTS produces a second scan per arm and can reorder
    # the page into a full-table self-join under production RLS policies.
    assert len(scans) == 2
    visited = sum(
        (node["Actual Rows"] + node.get("Rows Removed by Filter", 0)) * node["Actual Loops"]
        for node in scans
    )
    assert visited <= 200, f"Type page visited {visited} rows for 200 matching records"
    assert all(node.get("Index Name") for node in scans if node["Actual Loops"])


@pytest.mark.parametrize("direction", [SortDirection.ASC, SortDirection.DESC])
def test_type_pages_keep_main_members_branch_scope_and_access(
    db_session, project, normal_user, direction
):
    member(db_session, project, normal_user)
    reader = AccessPrincipal("user", str(normal_user.id))
    merged = create_branch(db_session, project, "Merged")
    private = create_branch(db_session, project, "Private")
    records = []
    for name, branch_id, entity_type in (
        ("Alpha", None, "selected"),
        ("Beta", merged.id, "selected"),
        ("Gamma", None, "selected"),
        ("Hidden", None, "selected"),
        ("Archived", None, "selected"),
        ("Private", private.id, "selected"),
        ("Other type", None, "other"),
    ):
        entity = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch_id,
            canonical_name=name,
            entity_type=entity_type,
            archived_at=datetime.now(UTC) if name == "Archived" else None,
        )
        with selected_branch_scope(branch_id):
            db_session.add(entity)
            db_session.flush()
        records.append(entity)
    join_main(db_session, project, merged)
    keys = define_dimension(db_session, project, "visibility", ["staff"])
    restrict_entity(db_session, keys, records[3].id, "staff")
    expected = ["Alpha", "Beta", "Gamma"]
    if direction is SortDirection.DESC:
        expected.reverse()
    with (
        tenant_scope(project.tenant_id),
        principal_scope(reader),
    ):
        with selected_branch_scope(None):
            assert [
                row.name
                for offset in range(3)
                for row in _page(db_session, project, direction=direction, limit=1, offset=offset)
            ] == expected
            assert _page(db_session, project, direction=direction, limit=1, offset=3) == []
        with selected_branch_scope(private.id):
            assert {row.name for row in _page(db_session, project)} == {
                "Alpha",
                "Beta",
                "Gamma",
                "Private",
            }
