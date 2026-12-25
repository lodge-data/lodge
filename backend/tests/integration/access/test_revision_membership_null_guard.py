"""A NULL revision never reaches the entity-graph membership tables.

``effective_revision_membership_cte`` guards its delta scan with
``revision IS NOT NULL`` so a bound NULL plans no membership scan. The guard
must change no result, with or without a revision, at the CTE and at the call
sites that bind a NULL revision.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import event, text

import backend.modules.ontology.identity_resolution as ir
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.modules.ontology.identity_resolution.revisions.merged_members import (
    resolution_merged_member_ids,
)
from backend.modules.ontology.identity_resolution.revisions.revision_effective_store import (
    invalidate_effective_memberships,
)
from backend.modules.ontology.identity_resolution.revisions.revision_sql import (
    effective_revision_membership_cte,
)
from backend.modules.ontology.read_models.revision_entity_relationship_window import (
    canonical_relationship_window_for_entity,
)
from backend.modules.ontology.read_models.revision_relationship_rows import (
    canonical_relationship_rows_for_entities,
    canonical_relationship_rows_for_project,
)
from backend.modules.ontology.timeseries.resolution_sources import source_owners
from tests.unit.ontology.test_identity_resolution_revision_activation import _merge_pairs

pytestmark = pytest.mark.integration

_MEMBERSHIP_TABLES = {"entity_graph_revision_memberships", "entity_graph_effective_memberships"}
_GUARD = "AND CAST(:active_revision_id AS uuid) IS NOT NULL"
_BOUND_NULL_GUARD = "AND CAST(NULL AS uuid) IS NOT NULL"
_CTE_OPTIONS = [
    {},
    {"include_self_overrides": True},
    {"include_self_overrides": True, "inline": True},
    {"materialized": True},
    {"member_entity_filter_sql": "membership.member_entity_id IS NOT NULL"},
]


def _plan_relations(plan: dict) -> set[str]:
    """The tables a plan can read.

    Row security keeps a branch that is constantly false or NULL in the plan, under
    a one-time filter that never runs it. An analyzed plan reports what did not run.
    """
    if plan.get("One-Time Filter") in {"false", "NULL::boolean"} or plan.get("Actual Loops") == 0:
        return set()
    found = {plan["Relation Name"]} if "Relation Name" in plan else set()
    for child in plan.get("Plans", ()):
        found |= _plan_relations(child)
    return found


def _scans_membership(cursor, sql: str, params: dict | None = None, *, run: bool = False) -> bool:
    options = "ANALYZE, FORMAT JSON" if run else "FORMAT JSON"
    cursor.execute(f"EXPLAIN ({options}) {sql}", params)
    return bool(_plan_relations(cursor.fetchone()[0][0]["Plan"]) & _MEMBERSHIP_TABLES)


def _cte_query(options: dict) -> str:
    return (
        f"WITH RECURSIVE {effective_revision_membership_cte(**options)} "
        "SELECT canonical_entity_id, member_entity_id, membership_status, source_decision_id "
        "FROM effective_revision_memberships ORDER BY member_entity_id"
    )


def _psycopg(sql: str) -> str:
    return sql.replace(":active_revision_id", "%(active_revision_id)s")


@pytest.mark.parametrize("stored", [False, True], ids=["walked", "persisted"])
def test_null_guard_keeps_every_membership_result(db_session, project, stored):
    revision, _, retired = _merge_pairs(db_session, project, pairs=2)
    ir.activate_entity_graph_revision(
        db_session, revision_id=revision.id, tenant_id=project.tenant_id
    )
    if not stored:
        invalidate_effective_memberships(db_session, revision_ids=[revision.id])
    db_session.commit()

    for options in _CTE_OPTIONS:
        guarded = _cte_query(options)
        assert guarded.count(_GUARD) == 1
        for revision_id in (revision.id, None):
            params = {"active_revision_id": revision_id}
            expected = db_session.execute(text(guarded.replace(_GUARD, "")), params).all()
            assert db_session.execute(text(guarded), params).all() == expected, options
            if revision_id is None:
                assert expected == []
            elif options.get("include_self_overrides"):
                assert {row.member_entity_id for row in expected} >= {e.id for e in retired}


def test_null_revision_plan_has_no_membership_scan(db_session, project):
    # Membership rows give the unguarded planner something to scan.
    _merge_pairs(db_session, project, pairs=1)
    cursor = db_session.connection().connection.driver_connection.cursor()
    for options in _CTE_OPTIONS:
        sql = _cte_query(options)
        guarded, unguarded = _psycopg(sql), _psycopg(sql.replace(_GUARD, ""))
        assert not _scans_membership(cursor, guarded, {"active_revision_id": None}), options
        # Sensitivity: a revision, or the SQL without the guard, still scans.
        assert _scans_membership(cursor, guarded, {"active_revision_id": str(uuid.uuid4())})
        assert _scans_membership(cursor, unguarded, {"active_revision_id": None}), options


def test_call_sites_without_revision_skip_membership_scan(db_session, project):
    """Relationship list, entity windows and source owners bind a NULL revision."""

    people = [
        Entity(
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="person",
            canonical_name=f"Person {index}",
        )
        for index in range(4)
    ]
    db_session.add_all(people)
    db_session.flush()
    sources, targets = people[:2], people[2:]
    for source, target in ((sources[0], targets[1]), (targets[0], sources[1])):
        db_session.add(
            EntityRelationship(
                project_id=project.id,
                tenant_id=project.tenant_id,
                from_entity_id=source.id,
                to_entity_id=target.id,
                relationship_type="knows",
            )
        )
    db_session.commit()
    assert project.active_entity_graph_revision_id is None

    statements: list[str] = []
    bind = db_session.connection()

    def capture(conn, cursor, statement, parameters, context, executemany):
        if "effective_revision_memberships" in statement:
            statements.append(cursor.mogrify(statement, parameters).decode())

    event.listen(bind, "before_cursor_execute", capture)
    try:
        listed = canonical_relationship_rows_for_project(
            db_session, project_id=project.id, tenant_id=project.tenant_id, limit=100
        )
        _, window, total = canonical_relationship_window_for_entity(
            db_session, sources[0].id, limit=100
        )
        batched, totals = canonical_relationship_rows_for_entities(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_ids=[sources[0].id, targets[0].id],
            limit_per_entity=100,
        )
        owners = source_owners(
            db_session,
            entity_ids=[sources[0].id],
            tenant_id=project.tenant_id,
            project_id=project.id,
        )
    finally:
        event.remove(bind, "before_cursor_execute", capture)

    assert len(listed) == 2
    assert [row.canonical_to_entity_id for row in window] == [targets[1].id]
    assert total == 1
    assert totals == {sources[0].id: 1, targets[0].id: 1}
    assert set(batched) == {sources[0].id, targets[0].id}
    assert owners == {sources[0].id: {sources[0].id}}
    # One list, two reads per entity window (any links at all, then the page), one owner lookup.
    assert len(statements) == 6
    cursor = db_session.connection().connection.driver_connection.cursor()
    for statement in statements:
        assert _BOUND_NULL_GUARD in statement
        cursor.execute(statement)
        guarded_rows = cursor.fetchall()
        cursor.execute(statement.replace(_BOUND_NULL_GUARD, ""))
        assert cursor.fetchall() == guarded_rows
        # Run it: the plan also covers merged records of linked projects, of which
        # there are none here.
        assert not _scans_membership(cursor, statement, run=True), statement


def test_merged_members_without_active_head_skips_the_walk(db_session, project):
    statements: list[str] = []
    bind = db_session.connection()

    def capture(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    def merged(entity_ids):
        statements.clear()
        event.listen(bind, "before_cursor_execute", capture)
        try:
            return resolution_merged_member_ids(
                db_session, project_ids=[project.id], entity_ids=entity_ids
            )
        finally:
            event.remove(bind, "before_cursor_execute", capture)

    def walked():
        return any(table in sql for sql in statements for table in _MEMBERSHIP_TABLES)

    assert merged([uuid.uuid4()]) == set()
    assert statements and not walked()
    # Sensitivity: once a merge is active the walk runs and finds it.
    revision, _, retired = _merge_pairs(db_session, project, pairs=1)
    ir.activate_entity_graph_revision(
        db_session, revision_id=revision.id, tenant_id=project.tenant_id
    )
    db_session.commit()
    assert merged([retired[0].id]) == {retired[0].id}
    assert walked()
