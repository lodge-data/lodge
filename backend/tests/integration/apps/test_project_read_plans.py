"""The project-read policy adds an InitPlan and changes no plan around it.

Each statement is explained as the runtime role for a person who reads the
project, with the policy in place and again with ``lodge_project_read`` dropped
in a transaction that is rolled back. The scans of the policed tables must be
the same nodes on the same indexes, and the readable-projects lookup must be a
single InitPlan on the table's primary key, never a hashed SubPlan the planner
rebuilds on every rescan. The statements are the shapes of the identity
resolution blocking lookup, the layered merge's batch updates and the cohort
reads; ``test_layered_merge_plans`` and ``test_timeseries_selective_cohort``
run the real statements of those paths under a project reader as well.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.migrations.project_read_policy import (
    CHILD_TABLES,
    CHILD_TABLES_BY_PARENT_ARRAY,
    CHILD_TABLES_BY_PROBE,
    RECORD_TABLES,
)
from backend.tests.support.owner_privileges import schema_owner
from backend.tests.support.project_read_world import ProjectReadWorld, project_read_world
from backend.tests.support.publication_sources import declare, published_app
from backend.tests.support.query_plans import plan_nodes

pytestmark = pytest.mark.integration

_FILLER = 3_000

_STATEMENTS = {
    "identity resolution blocking": (
        "SELECT id FROM entities WHERE project_id = :project AND tenant_id = :tenant "
        "AND entity_type = 'person' AND archived_at IS NULL "
        "AND NULLIF(lower(regexp_replace(TRIM(BOTH FROM canonical_name), '\\s+', ' ', 'g')), '') "
        "= 'jane doe'"
    ),
    "merge repoints identifier claims": (
        "UPDATE entity_identifier_claims SET entity_id = :keeper "
        "WHERE project_id = :project AND entity_id = ANY(:losers)"
    ),
    "merge repoints provenance": (
        "UPDATE ontology_property_provenance SET entity_id = :keeper "
        "WHERE project_id = :project AND entity_id = ANY(:losers)"
    ),
    "merge archives losers": (
        "UPDATE entities SET archived_at = now() WHERE project_id = :project AND id = ANY(:losers)"
    ),
    "merge repoints property values": (
        "UPDATE ontology_property_values SET entity_id = :keeper "
        "WHERE project_id = :project AND entity_id = ANY(:losers)"
    ),
    "merge repoints relationships": (
        "UPDATE entity_relationships SET from_entity_id = :keeper "
        "WHERE project_id = :project AND from_entity_id = ANY(:losers)"
    ),
    "document chunks of a document": ("SELECT id FROM document_chunks WHERE document_id = :keeper"),
    "timeseries cache of entities": (
        "SELECT id FROM entity_timeseries_cache WHERE entity_id = ANY(:losers)"
    ),
    "projection nodes": (
        "SELECT id FROM network_graph_projection_nodes WHERE projection_id = :keeper"
    ),
    "projection edges": (
        "SELECT id FROM network_graph_projection_edges WHERE projection_id = :keeper"
    ),
    "workspace entities": (
        "SELECT id FROM network_workspace_entities WHERE workspace_id = :keeper"
    ),
    "document elements": ("SELECT id FROM document_elements WHERE document_id = :keeper"),
    "cohort property read": (
        "SELECT entity_id FROM ontology_property_values "
        "WHERE project_id = :project AND property_name = 'score' AND tenant_id = :tenant"
    ),
}


@pytest.fixture
def world(owner_engine: Engine) -> Iterator[ProjectReadWorld]:
    with project_read_world(owner_engine) as built:
        with owner_engine.begin() as connection:
            for project in (built.project_a, built.project_b):
                connection.execute(
                    text(
                        "INSERT INTO entities (id, project_id, tenant_id, entity_type, "
                        "canonical_name, created_at, updated_at) "
                        "SELECT gen_random_uuid(), :p, :t, 'person', 'Filler ' || n, now(), now() "
                        "FROM generate_series(1, :n) n"
                    ),
                    {"p": project, "t": built.tenant, "n": _FILLER},
                )
        with owner_engine.connect().execution_options(isolation_level="AUTOCOMMIT") as autocommit:
            autocommit.execute(text("ANALYZE entities"))
        yield built


def _shape(plan: dict[str, Any]) -> list[tuple[str, str | None, str | None]]:
    """Scans and joins outside any InitPlan, in plan order.

    Memoize is a cache the planner puts over the same index scan when its row
    estimate favours it, not another way to read a table, so it is left out.
    """
    nodes: list[tuple[str, str | None, str | None]] = []

    def walk(node: dict[str, Any]) -> None:
        if node["Node Type"] != "Memoize":
            nodes.append((node["Node Type"], node.get("Relation Name"), node.get("Index Name")))
        for child in node.get("Plans", []):
            if child.get("Parent Relationship") not in {"InitPlan", "SubPlan"}:
                walk(child)

    walk(plan)
    return nodes


def _hashed_subplans(plan: dict[str, Any]) -> int:
    """How often the plan's filters probe a hashed SubPlan.

    The per-field read policy (migration 0959) uses one on purpose, on the tables
    with one row per property. The project-read policy must never add its own.
    """
    return json.dumps(plan).count("hashed SubPlan")


def _explain(session: Session, sql: str, params: dict[str, Any]) -> dict[str, Any]:
    plan = session.execute(text("EXPLAIN (FORMAT JSON) " + sql), params).scalar_one()
    return plan[0]["Plan"]


def _readable_lookups(plan: dict[str, Any]) -> list[tuple[dict[str, Any], bool]]:
    """Each readable-projects scan with whether it sits inside an InitPlan subtree."""
    found: list[tuple[dict[str, Any], bool]] = []

    def walk(node: dict[str, Any], inside: bool) -> None:
        inside = inside or node.get("Parent Relationship") == "InitPlan"
        if node.get("Relation Name") == "principal_readable_projects":
            found.append((node, inside))
        for child in node.get("Plans", []):
            walk(child, inside)

    walk(plan, False)
    return found


def _assert_sources_are_an_initplan(policed: dict[str, Any]) -> None:
    """The source-project function runs once per statement, inside the policy's array."""
    sources = [
        node
        for node in plan_nodes(policed)
        if node.get("Node Type") == "Function Scan"
        and node.get("Function Name") == "lodge_viewer_source_projects"
    ]
    assert sources, "the policy reads the approved source projects of the publication"
    assert all(node.get("Parent Relationship") in {"InitPlan", "Member"} for node in sources)
    assert all(
        node.get("Subplan Name") is None or "InitPlan" in node["Subplan Name"] for node in sources
    )


def _run_shape_check(session: Session, sql: str, params: dict[str, Any]) -> dict[str, Any]:
    """Explain ``sql`` with and without the policy; the scans must not differ."""
    session.execute(text("SET LOCAL enable_seqscan = off"))
    policed = _explain(session, sql, params)
    with schema_owner(session):
        for table in RECORD_TABLES:
            session.execute(text(f"DROP POLICY lodge_project_read ON {table}"))
    unpoliced = _explain(session, sql, params)
    assert _hashed_subplans(policed) == _hashed_subplans(unpoliced), policed
    assert _shape(policed) == _shape(unpoliced), (
        f"the policy changed the plan:\n{json.dumps(policed)}\n"
        f"--- without:\n{json.dumps(unpoliced)}"
    )
    return policed


@pytest.mark.parametrize("statement", sorted(_STATEMENTS))
def test_an_app_viewer_with_an_approved_source_adds_no_probe_and_changes_no_index(
    engine: Engine, owner_engine: Engine, world: ProjectReadWorld, statement: str
) -> None:
    """A viewer of an app that reads a source project plans like any other reader."""
    w = world
    params = {
        "project": w.project_a,
        "tenant": w.tenant,
        "keeper": uuid.uuid4(),
        "losers": [uuid.uuid4(), uuid.uuid4()],
    }
    with published_app(owner_engine, w) as app:
        declare(owner_engine, w, app, app.source)
        viewer = AccessPrincipal(
            "public_app",
            f"public-app:{app.publication}",
            viewer_project_id=app.home,
            viewer_publication_id=app.publication,
        )
        with Session(engine) as session, tenant_scope(w.tenant), principal_scope(viewer):
            policed = _run_shape_check(session, _STATEMENTS[statement], params)
            session.rollback()
    _assert_sources_are_an_initplan(policed)
    parents = {parent for _, parent in CHILD_TABLES.values()}
    probes = [
        node
        for node in plan_nodes(policed)
        if node.get("Parent Relationship") == "SubPlan"
        and node.get("Relation Name") in parents
        and not any(table in _STATEMENTS[statement] for table in CHILD_TABLES_BY_PROBE)
    ]
    assert not probes, probes


def test_the_source_function_runs_once_per_statement_not_once_per_row(
    engine: Engine, owner_engine: Engine, world: ProjectReadWorld
) -> None:
    """Reading thousands of rows calls the function once: it is an InitPlan, not a filter call."""
    w = world
    with published_app(owner_engine, w) as app:
        declare(owner_engine, w, app, app.source)
        viewer = AccessPrincipal(
            "public_app",
            f"public-app:{app.publication}",
            viewer_project_id=app.home,
            viewer_publication_id=app.publication,
        )
        with Session(engine) as session, tenant_scope(w.tenant), principal_scope(viewer):
            analyzed = session.execute(
                text(
                    "EXPLAIN (ANALYZE, FORMAT JSON) "
                    "SELECT id FROM entities WHERE project_id = :project"
                ),
                {"project": w.project_a},
            ).scalar_one()[0]["Plan"]
            session.rollback()
    calls = [
        node
        for node in plan_nodes(analyzed)
        if node.get("Function Name") == "lodge_viewer_source_projects"
    ]
    assert calls and all(node.get("Actual Loops") == 1 for node in calls), calls


@pytest.mark.parametrize("statement", sorted(_STATEMENTS))
def test_the_policy_changes_no_plan_and_stays_an_initplan(
    engine: Engine, world: ProjectReadWorld, statement: str
) -> None:
    w = world
    params = {
        "project": w.project_a,
        "tenant": w.tenant,
        "keeper": uuid.uuid4(),
        "losers": [uuid.uuid4(), uuid.uuid4()],
    }
    sql = _STATEMENTS[statement]
    reader = AccessPrincipal("user", str(w.member))
    with Session(engine) as session, tenant_scope(w.tenant), principal_scope(reader):
        # Without sequential scans the plan shows the index a statement could use.
        session.execute(text("SET LOCAL enable_seqscan = off"))
        policed = _explain(session, sql, params)
        with schema_owner(session):
            for table in RECORD_TABLES:
                session.execute(text(f"DROP POLICY lodge_project_read ON {table}"))
        unpoliced = _explain(session, sql, params)
        session.rollback()
    assert _hashed_subplans(policed) == _hashed_subplans(unpoliced), policed
    assert _shape(policed) == _shape(unpoliced), (
        f"the policy changed the plan:\n{json.dumps(policed)}\n"
        f"--- without:\n{json.dumps(unpoliced)}"
    )
    parents = {parent for _, parent in CHILD_TABLES.values()}
    probes = [
        node
        for node in plan_nodes(policed)
        if node.get("Parent Relationship") == "SubPlan" and node.get("Relation Name") in parents
    ]
    if any(table in sql for table in CHILD_TABLES_BY_PROBE):
        # A cache row is admitted by one probe of its entity's primary key.
        assert probes, "the timeseries cache is read through its parent"
        assert all(n["Node Type"] in {"Index Scan", "Index Only Scan"} for n in probes), probes
        assert all(n["Index Name"].endswith("_pkey") for n in probes), probes
    elif any(table in sql for table in CHILD_TABLES_BY_PARENT_ARRAY):
        # The parent ids are an array built once, never a probe per child row.
        assert not probes, probes
    lookups = _readable_lookups(policed)
    assert lookups, "the policy reads the caller's projects"
    receipts = [
        node
        for node in plan_nodes(policed)
        if node.get("Node Type") == "Function Scan"
        and node.get("Function Name") == "lodge_tenant_read_projects"
    ]
    assert receipts, "the policy reads the tenant capability receipt"
    assert all(node.get("Parent Relationship") in {"InitPlan", "Member"} for node in receipts)
    assert all(
        node.get("Subplan Name") is None or "InitPlan" in node["Subplan Name"] for node in receipts
    )
    _assert_sources_are_an_initplan(policed)
    for lookup, inside in lookups:
        assert inside, f"the lookup must be inside an InitPlan: {lookup}"
        # The lookup reaches the table by its primary key (a bitmap scan on a
        # table this small is the same index), never a sequential scan.
        scans = list(plan_nodes(lookup))
        assert not [n for n in scans if n["Node Type"] == "Seq Scan"], lookup
        assert "principal_readable_projects_pkey" in {n.get("Index Name") for n in scans}, lookup


_PROJECTIONS_PER_PROJECT = 4
_NODES_PER_PROJECTION = 400
_EDGES_PER_PROJECTION = 3_000


@pytest.fixture
def graph(owner_engine: Engine, world: ProjectReadWorld) -> dict[str, Any]:
    """Eight projections (more parents than the planner would scan whole) with thousands of rows."""
    w = world
    projections: dict[uuid.UUID, list[uuid.UUID]] = {w.project_a: [], w.project_b: []}
    with owner_engine.begin() as connection:
        # The edges' relationship references are not what is under test.
        connection.execute(text("SET LOCAL session_replication_role = replica"))
        for project in projections:
            entities = list(
                connection.execute(
                    text("SELECT id FROM entities WHERE project_id = :p ORDER BY id LIMIT :n"),
                    {"p": project, "n": _NODES_PER_PROJECTION},
                ).scalars()
            )
            for _ in range(_PROJECTIONS_PER_PROJECT):
                projection = uuid.uuid4()
                projections[project].append(projection)
                connection.execute(
                    text(
                        "INSERT INTO network_graph_projections (id, tenant_id, project_id, "
                        "graph_signature, layout_algorithm) VALUES (:id, :t, :p, :sig, 'fa2')"
                    ),
                    {"id": projection, "t": w.tenant, "p": project, "sig": str(projection)},
                )
                for i, entity in enumerate(entities):
                    connection.execute(
                        text(
                            "INSERT INTO network_graph_projection_nodes (id, tenant_id, "
                            "projection_id, entity_id, x, y, lod_rank) "
                            "VALUES (gen_random_uuid(), :t, :proj, :e, 0, 0, :i)"
                        ),
                        {"t": w.tenant, "proj": projection, "e": entity, "i": i},
                    )
                connection.execute(
                    text(
                        "INSERT INTO network_graph_projection_edges (id, tenant_id, "
                        "projection_id, relationship_id, from_entity_id, to_entity_id, "
                        "relationship_type, lod_rank) SELECT gen_random_uuid(), :t, :proj, "
                        "gen_random_uuid(), :a, :b, 'knows', n FROM generate_series(1, :n) n"
                    ),
                    {
                        "t": w.tenant,
                        "proj": projection,
                        "a": entities[0],
                        "b": entities[1],
                        "n": _EDGES_PER_PROJECTION,
                    },
                )
    with owner_engine.connect().execution_options(isolation_level="AUTOCOMMIT") as autocommit:
        for table in (
            "network_graph_projections",
            "network_graph_projection_nodes",
            "network_graph_projection_edges",
        ):
            autocommit.execute(text(f"ANALYZE {table}"))
    return {"projections": projections, "world": w}


_GRAPH_READS = {
    "all edges of one projection": (
        "SELECT count(*) FROM network_graph_projection_edges WHERE projection_id = :projection"
    ),
    "all nodes of one projection": (
        "SELECT count(*) FROM network_graph_projection_nodes WHERE projection_id = :projection"
    ),
    "nodes joined to entities": (
        "SELECT count(*) FROM network_graph_projection_nodes n "
        "JOIN entities e ON e.id = n.entity_id WHERE n.projection_id = :projection"
    ),
}


def _timed(session: Session, sql: str, params: dict[str, Any]) -> tuple[dict[str, Any], float]:
    """The plan and the best execution time of three runs, in milliseconds."""
    best = float("inf")
    plan: dict[str, Any] = {}
    for _ in range(3):
        result = session.execute(text("EXPLAIN (ANALYZE, FORMAT JSON) " + sql), params)
        explained = result.scalar_one()[0]
        best = min(best, explained["Execution Time"])
        plan = explained["Plan"]
    return plan, best


@pytest.mark.parametrize("read", sorted(_GRAPH_READS))
def test_children_read_through_a_parent_array_without_a_per_row_probe(
    engine: Engine, graph: dict[str, Any], read: str, record_property
) -> None:
    w: ProjectReadWorld = graph["world"]
    params = {"projection": graph["projections"][w.project_a][0]}
    sql = _GRAPH_READS[read]
    reader = AccessPrincipal("user", str(w.member))
    with Session(engine) as session, tenant_scope(w.tenant), principal_scope(reader):
        policed, with_policy = _timed(session, sql, params)
        with schema_owner(session):
            for table in CHILD_TABLES_BY_PARENT_ARRAY:
                session.execute(text(f"DROP POLICY lodge_project_read ON {table}"))
        unpoliced, without_policy = _timed(session, sql, params)
        session.rollback()
    parents = {parent for _, parent in CHILD_TABLES_BY_PARENT_ARRAY.values()}
    probes = [
        node
        for node in plan_nodes(policed)
        if node.get("Parent Relationship") == "SubPlan" and node.get("Relation Name") in parents
    ]
    assert not probes, f"a per-row probe of the parent remains: {probes}"
    assert _hashed_subplans(policed) == _hashed_subplans(unpoliced), policed
    assert _shape(policed) == _shape(unpoliced), (
        f"the policy changed the plan:\n{json.dumps(policed)}\n"
        f"--- without:\n{json.dumps(unpoliced)}"
    )
    record_property("with_policy_ms", round(with_policy, 1))
    record_property("without_policy_ms", round(without_policy, 1))
    print(f"\nTIMING {read}: with policy {with_policy:.1f} ms, without {without_policy:.1f} ms")
    # The parent array is built once; the read costs the same order as without it.
    assert with_policy <= 2 * without_policy + 25, (with_policy, without_policy)
