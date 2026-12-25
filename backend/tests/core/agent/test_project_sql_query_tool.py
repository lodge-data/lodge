"""Coverage for the unified read-only project SQL agent tool."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.core.agent.project_sql_query_tool import (
    ENTITY_RELATIONS,
    GRAPH_RELATIONS,
    QueryProjectSqlTool,
)
from backend.core.network.projections.export import export_graph_projection_snapshot
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.projects.projects import Project
from backend.tests.integration.tabular.test_governed_table_reader import (
    native_storage as native_storage,
)
from backend.tests.support.project_sql_graph import graph_fixture as _graph_fixture

pytestmark = pytest.mark.integration


def _tool(session_factory, project: Project, *tables) -> QueryProjectSqlTool:
    return QueryProjectSqlTool(
        session_factory,
        project.id,
        [
            {
                "id": str(table.id),
                "pg_table_name": table.pg_table_name,
                "display_name": table.display_name,
                "columns": table.columns,
                "row_count": table.row_count,
            }
            for table in tables
        ],
        user_id=project.owner_id,
    )


def test_catalog_lists_tables_and_graph_relations(
    session_factory,
    project: Project,
    sales_table,
) -> None:
    tool = _tool(session_factory, project, sales_table)

    result = tool._execute_sync({"action": "catalog"})

    assert "error" not in result, result
    names = {row["name"] for row in result["rows"]}
    assert sales_table.pg_table_name in names
    assert {"graph_projection", "graph_nodes", "graph_edges"}.issubset(names)


def test_graph_catalog_has_projection_source_ref(
    session_factory,
    db_session: Session,
    project: Project,
) -> None:
    projection = _graph_fixture(db_session, project)
    tool = _tool(session_factory, project)

    result = tool._execute_sync({"action": "catalog", "scope": "graph"})

    assert "error" not in result, result
    assert result["source_refs"] == [
        {
            "kind": "network_graph_projection",
            "id": str(projection.id),
            "locator": None,
            "label": "Network graph projection",
            "edge_type": "cites",
        }
    ]


def test_schema_guides_network_topology_analysis(session_factory, project: Project) -> None:
    tool = _tool(session_factory, project)

    description = tool.schema()["description"]

    assert "prominent neighborhoods" in description
    assert "graph_nodes where degree > 0" in description
    assert "graph_edges/graph_nodes to verify" in description


def test_graph_nodes_expose_resolved_entity_properties(session_factory, project: Project) -> None:
    """graph_nodes carries the resolved entity JSONB property bag so numeric
    business facts aggregate over the governed graph, not the raw DataTables."""
    tool = _tool(session_factory, project)

    node_columns = {column["name"] for column in GRAPH_RELATIONS["graph_nodes"]["columns"]}
    assert "properties" in node_columns

    description = tool.schema()["description"]
    assert "graph_nodes.properties" in description
    assert "rather than the raw source DataTables" in description


def test_table_sql_uses_project_datatables(session_factory, project: Project, sales_table) -> None:
    tool = _tool(session_factory, project, sales_table)

    result = tool._execute_sync(
        {
            "action": "sql",
            "sql": f'SELECT product, amount FROM "{sales_table.pg_table_name}" ORDER BY id',
        }
    )

    assert "error" not in result, result
    assert result["rows"][0] == {"product": "widget", "amount": 10.0}
    assert result["source_refs"][0]["id"] == str(sales_table.id)


def test_table_sql_pages_without_rewriting_the_query(
    session_factory, project: Project, sales_table, monkeypatch
) -> None:
    from backend.core.tables.duckdb import registered

    original = registered.query_registered_arrow_inputs
    fetch_limits = []

    def capture(sql, inputs, **kwargs):
        fetch_limits.append(kwargs.get("max_rows"))
        return original(sql, inputs, **kwargs)

    monkeypatch.setattr(registered, "query_registered_arrow_inputs", capture)
    tool = _tool(session_factory, project, sales_table)
    query = f'SELECT product, amount FROM "{sales_table.pg_table_name}" ORDER BY id'

    first = tool._execute_sync({"action": "sql", "sql": query, "max_rows": 1})
    second = tool._execute_sync({"action": "sql", "sql": query, "max_rows": 1, "offset": 1})

    assert first["rows"] == [{"product": "widget", "amount": 10.0}]
    assert first["truncated"] is True
    assert second["rows"] == [{"product": "gadget", "amount": 25.5}]
    assert second["offset"] == 1
    assert set(tool.paged_collections()) == {"rows", "source_refs"}
    assert fetch_limits == [2, 2]


def test_graph_sql_reads_fresh_projection(
    session_factory,
    db_session: Session,
    project: Project,
) -> None:
    projection = _graph_fixture(db_session, project)
    tool = _tool(session_factory, project)

    result = tool._execute_sync(
        {
            "action": "sql",
            "scope": "graph",
            "sql": "SELECT label, degree FROM graph_nodes ORDER BY degree DESC, label DESC",
        }
    )

    assert "error" not in result, result
    assert result["graph_projection"]["projection_id"] == str(projection.id)
    assert result["rows"] == [
        {"label": "Semaglutide", "degree": 1},
        {"label": "Obesity Recidivism", "degree": 1},
    ]


def test_graph_edges_expose_source_target_aliases(
    session_factory,
    db_session: Session,
    project: Project,
) -> None:
    _graph_fixture(db_session, project)
    tool = _tool(session_factory, project)

    result = tool._execute_sync(
        {
            "action": "sql",
            "scope": "graph",
            "sql": "SELECT source_label, target_label, edge_type FROM graph_edges",
        }
    )

    assert "error" not in result, result
    assert result["rows"] == [
        {
            "source_label": "Semaglutide",
            "target_label": "Obesity Recidivism",
            "edge_type": "TREATS",
        }
    ]


def test_mixed_graph_and_table_sql_is_rejected(
    session_factory,
    db_session: Session,
    project: Project,
    sales_table,
) -> None:
    _graph_fixture(db_session, project)
    tool = _tool(session_factory, project, sales_table)

    result = tool._execute_sync(
        {
            "action": "sql",
            "sql": (f'SELECT * FROM graph_nodes gn JOIN "{sales_table.pg_table_name}" s ON true'),
        }
    )

    assert "Mixed graph/ontology and DataTable SQL is not supported" in result["error"]


def _operational_fact(session: Session, project: Project, **props: object) -> Entity:
    """An operational-stratum entity: a computed fact the projection excludes."""
    session.add(
        EntityTypeDefinition(
            id=uuid.uuid4(),
            project_id=project.id,
            tenant_id=project.tenant_id,
            name="exposure_fact",
            display_name="Exposure Fact",
            stratum="operational",
        )
    )
    entity = Entity(
        id=uuid.uuid4(),
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="exposure_fact",
        canonical_name="Acme CU Exposure",
        mention_count=0,
        properties=dict(props),
    )
    session.add(entity)
    session.commit()
    return entity


def test_ontology_entities_read_operational_facts_without_projection(
    session_factory,
    db_session: Session,
    project: Project,
) -> None:
    """Operational facts are excluded from the network projection, so graph_nodes
    can never return them. ontology_entities reads the live entity table directly,
    with no projection freshness gate."""
    fact = _operational_fact(db_session, project, loss_ratio="1.10", premium_usd="2500000")
    tool = _tool(session_factory, project)

    result = tool._execute_sync(
        {
            "action": "sql",
            "scope": "graph",
            "sql": (
                "SELECT entity_id, label, stratum, "
                "properties->>'loss_ratio' AS loss_ratio "
                "FROM ontology_entities WHERE entity_type = 'exposure_fact'"
            ),
        }
    )

    assert "error" not in result, result
    assert result["rows"] == [
        {
            "entity_id": str(fact.id),
            "label": "Acme CU Exposure",
            "stratum": "operational",
            "loss_ratio": "1.10",
        }
    ]
    # No projection was built; the read still succeeded (not gated on freshness).
    assert "graph_projection" not in result
    # The surfaced entity is cited so a downstream artifact traces back to it.
    assert result["source_refs"] == [
        {
            "kind": "entity",
            "id": str(fact.id),
            "locator": None,
            "label": None,
            "edge_type": "cites",
        }
    ]


def test_ontology_relationships_read_live_edges(
    session_factory,
    db_session: Session,
    project: Project,
) -> None:
    _graph_fixture(db_session, project)
    tool = _tool(session_factory, project)

    result = tool._execute_sync(
        {
            "action": "sql",
            "scope": "graph",
            "sql": ("SELECT from_label, to_label, relationship_type FROM ontology_relationships"),
        }
    )

    assert "error" not in result, result
    assert result["rows"] == [
        {
            "from_label": "Semaglutide",
            "to_label": "Obesity Recidivism",
            "relationship_type": "TREATS",
        }
    ]


def test_ontology_and_datatable_mixed_is_rejected(
    session_factory,
    db_session: Session,
    project: Project,
    sales_table,
) -> None:
    _operational_fact(db_session, project, premium_usd="1")
    tool = _tool(session_factory, project, sales_table)

    result = tool._execute_sync(
        {
            "action": "sql",
            "sql": (
                f'SELECT * FROM ontology_entities e JOIN "{sales_table.pg_table_name}" s ON true'
            ),
        }
    )

    assert "Mixed graph/ontology and DataTable SQL is not supported" in result["error"]


def test_catalog_lists_ontology_relations(
    session_factory,
    db_session: Session,
    project: Project,
) -> None:
    _operational_fact(db_session, project, premium_usd="1")
    tool = _tool(session_factory, project)

    result = tool._execute_sync({"action": "catalog"})

    assert "error" not in result, result
    by_name = {row["name"]: row for row in result["rows"]}
    assert set(ENTITY_RELATIONS).issubset(by_name)
    assert by_name["ontology_entities"]["kind"] == "ontology"
    # count reflects the live entity table (the one operational fact created here).
    assert by_name["ontology_entities"]["row_count"] == 1


def test_catalog_tables_scope_omits_ontology_relations(
    session_factory,
    db_session: Session,
    project: Project,
    sales_table,
) -> None:
    """scope='tables' lists only DataTables -- the graph/ontology catalog (and its
    count queries) is skipped, so ontology relations never appear."""
    _operational_fact(db_session, project, premium_usd="1")
    tool = _tool(session_factory, project, sales_table)

    result = tool._execute_sync({"action": "catalog", "scope": "tables"})

    assert "error" not in result, result
    names = {row["name"] for row in result["rows"]}
    assert sales_table.pg_table_name in names
    assert names.isdisjoint(set(ENTITY_RELATIONS) | set(GRAPH_RELATIONS))


def test_graph_snapshot_export_is_deterministic(
    db_session: Session,
    project: Project,
) -> None:
    projection = _graph_fixture(db_session, project)

    snapshot = export_graph_projection_snapshot(db_session, projection=projection)

    assert snapshot.manifest["projection_id"] == str(projection.id)
    assert [row["label"] for row in snapshot.nodes] == [
        "Semaglutide",
        "Obesity Recidivism",
    ]
    assert snapshot.edges[0]["relationship_type"] == "TREATS"
