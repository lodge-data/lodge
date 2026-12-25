"""A small entity profile must not scan unrelated graph records."""

from contextlib import contextmanager

import pytest
from sqlalchemy import event, text

import backend.modules.ontology.identity_resolution as ir
from backend.core.db.owner_operations import analyze_table
from backend.modules.ontology.read_model_components import active_component_entity_ids
from backend.modules.ontology.read_models.revision_entity_relationship_windows import (
    canonical_relationship_windows_for_entities,
)
from tests.integration.network.network_bundled_fixtures import _seed
from tests.unit.ontology.test_identity_resolution_revision_activation import _merge_pairs

pytestmark = pytest.mark.integration


@contextmanager
def _capture(session, marker):
    statements = []
    connection = session.connection()

    def record(_conn, _cursor, statement, parameters, _context, _many):
        if marker in statement:
            statements.append((statement, parameters))

    event.listen(connection, "before_cursor_execute", record)
    try:
        yield statements
    finally:
        event.remove(connection, "before_cursor_execute", record)


def _plan(session, statement, parameters):
    return (
        session.connection()
        .exec_driver_sql("EXPLAIN (ANALYZE, FORMAT JSON) " + statement, parameters)
        .scalar_one()[0]["Plan"]
    )


def _nodes(node):
    yield node
    for child in node.get("Plans", []):
        yield from _nodes(child)


def _visited(node):
    return (node.get("Actual Rows", 0) + node.get("Rows Removed by Filter", 0)) * node.get(
        "Actual Loops", 0
    )


def test_component_lookup_does_not_materialize_unrelated_memberships(db_session, project):
    revision, winners, members = _merge_pairs(db_session, project, pairs=1)
    ir.activate_entity_graph_revision(
        db_session, revision_id=revision.id, tenant_id=project.tenant_id
    )
    db_session.commit()
    db_session.execute(
        text("""
        INSERT INTO entity_graph_effective_memberships
          (id, tenant_id, revision_id, canonical_entity_id, member_entity_id,
           membership_status, created_at, updated_at)
        SELECT gen_random_uuid(), :tenant, :revision, gen_random_uuid(), gen_random_uuid(),
               'merged', now(), now() FROM generate_series(1, 20000)
    """),
        {"tenant": project.tenant_id, "revision": revision.id},
    )
    analyze_table(db_session, "entity_graph_effective_memberships")
    with _capture(db_session, "scoped_memberships AS") as statements:
        ids = active_component_entity_ids(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=None,
            entity_id=members[0].id,
        )
    assert ids == [winners[0].id, members[0].id]
    assert len(statements) == 1
    scans = [
        node
        for node in _nodes(_plan(db_session, *statements[0]))
        if node.get("Relation Name") == "entity_graph_effective_memberships"
    ]
    assert scans
    assert sum(_visited(node) for node in scans) < 100


def test_relationship_window_filters_endpoints_before_scope_joins(db_session, project):
    source, target, other, overlap, physical, bundled_id = _seed(db_session, project, None)
    # Every decoy is between two entities outside the requested source's component.
    db_session.execute(
        text("""
        INSERT INTO entity_relationships
        SELECT (jsonb_populate_record(NULL::entity_relationships,
                to_jsonb(template) || jsonb_build_object('id', gen_random_uuid()))).*
        FROM entity_relationships template CROSS JOIN generate_series(1, 20000)
        WHERE template.id = :id
    """),
        {"id": physical.id},
    )
    analyze_table(db_session, "entity_relationships")
    with _capture(db_session, "requested_canonical AS") as statements:
        windows = canonical_relationship_windows_for_entities(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_ids=[source.id],
            limit_per_entity=10,
        )
    assert {row.relationship_id for row in windows[source.id].rows} == {overlap.id, bundled_id}
    assert windows[source.id].total == 2
    # The emptiness check and the window read are both bounded.
    scans = [
        node
        for statement in statements
        for node in _nodes(_plan(db_session, *statement))
        if node.get("Relation Name") == "entity_relationships"
    ]
    assert scans
    assert sum(_visited(node) for node in scans) < 100
