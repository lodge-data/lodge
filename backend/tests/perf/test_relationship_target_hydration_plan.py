"""Opt-in PostgreSQL EXPLAIN/BUFFERS evidence for join-target hydration."""

from __future__ import annotations

import os
import uuid
from typing import Any

import pytest
from sqlalchemy import event, text
from sqlmodel import Session

from backend.core.db.owner_operations import analyze_table
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.tabular_mapping.materialization.join_targets import JoinTargetStore
from backend.modules.ontology.tabular_mapping.materialization.keys import _row_key
from backend.modules.ontology.tabular_mapping.materialization.target_hydration import (
    hydrate_relationship_target_cursors,
)
from backend.tests.unit.ontology.identity_resolution_source_contract_helpers import source_mapping

pytestmark = pytest.mark.skipif(
    os.environ.get("LODGE_RUN_RELATIONSHIP_RESOLUTION_BENCHMARK") != "1",
    reason="set LODGE_RUN_RELATIONSHIP_RESOLUTION_BENCHMARK=1",
)

_IDENTITIES = int(os.environ.get("LODGE_TARGET_HYDRATION_PLAN_IDENTITIES", "5000"))


def _plan_nodes(plan: dict[str, Any]) -> list[dict[str, Any]]:
    nodes = [plan]
    for child in plan.get("Plans", []):
        nodes.extend(_plan_nodes(child))
    return nodes


def test_join_target_hydration_explain_analyze_buffers(
    db_session: Session,
    project: Project,
) -> None:
    table, mapping = source_mapping(
        db_session,
        project,
        entity_type="hydration_target",
        identity_columns=["id"],
    )
    run = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        schema_fingerprint="hydration-plan",
        status="completed",
    )
    db_session.add(run)
    db_session.flush()
    for start in range(0, _IDENTITIES, 1000):
        entities = [
            Entity(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type="hydration_target",
                canonical_name=f"Target {index}",
            )
            for index in range(start, min(start + 1000, _IDENTITIES))
        ]
        db_session.add_all(entities)
        db_session.flush()
        db_session.add_all(
            [
                EntityTabularContribution(
                    tenant_id=project.tenant_id,
                    project_id=project.id,
                    datatable_id=table.id,
                    mapping_id=mapping.id,
                    materialization_run_id=run.id,
                    entity_id=entity.id,
                    row_key=_row_key(table.id, {"id": f"target-{index}"}),
                    identity_values={"id": f"target-{index}"},
                )
                for index, entity in zip(
                    range(start, min(start + 1000, _IDENTITIES)),
                    entities,
                )
            ]
        )
        db_session.flush()

    # Match the production history shape: several older contributions exist
    # for each requested row key. The query may inspect this bounded per-key
    # history, but must never sort the mapping-wide contribution population.
    db_session.execute(
        text(
            """INSERT INTO entity_tabular_contributions (
                   id, created_at, updated_at, tenant_id, project_id,
                   datatable_id, mapping_id, materialization_run_id, entity_id,
                   row_key, source_columns, identity_values, review_status
               )
               SELECT gen_random_uuid(), now(), current.updated_at - history.age,
                      current.tenant_id, current.project_id, current.datatable_id,
                      current.mapping_id, current.materialization_run_id,
                      current.entity_id, current.row_key, current.source_columns,
                      current.identity_values, current.review_status
               FROM entity_tabular_contributions current
               CROSS JOIN (
                   SELECT make_interval(days => ordinal) AS age
                   FROM generate_series(1, 4) ordinal
               ) history
               WHERE current.mapping_id = :mapping_id"""
        ),
        {"mapping_id": mapping.id},
    )

    relationship = {
        "relationship_type": "hydration_plan",
        "source_columns": ["source_id"],
        "target_identity_columns": ["id"],
        "join_table_id": str(uuid.uuid4()),
        "join_source_columns": ["source_id"],
        "join_target_columns": ["target_id"],
    }
    store = JoinTargetStore({0: relationship})
    for index in range(_IDENTITIES):
        store.add_join_column_rows([0], ["source_id", "target_id"], [(index, f"target-{index}")])
        store.add_source_key([0], index, [index])
    store.build()
    cursor = store.cursor(0)
    db_session.execute(
        text(
            """INSERT INTO entity_tabular_contributions (
                   id, created_at, updated_at, tenant_id, project_id,
                   datatable_id, mapping_id, materialization_run_id, entity_id,
                   row_key, source_columns, identity_values, review_status
               )
               SELECT gen_random_uuid(), now(), now(), :tenant_id, :project_id,
                      :datatable_id, :mapping_id, :run_id, :entity_id,
                      'unmatched-' || ordinal, '{}'::jsonb, '{}'::jsonb, 'accepted'
               FROM generate_series(1, 500000) ordinal"""
        ),
        {
            "tenant_id": project.tenant_id,
            "project_id": project.id,
            "datatable_id": table.id,
            "mapping_id": mapping.id,
            "run_id": run.id,
            "entity_id": entities[0].id,
        },
    )
    analyze_table(db_session, "entity_tabular_contributions")
    analyze_table(db_session, "entities")
    plans: list[dict[str, Any]] = []
    ddl: list[str] = []
    sql_statements = 0

    def capture(conn, _cursor, statement, parameters, _context, _executemany):
        nonlocal sql_statements
        sql_statements += 1
        normalized = statement.lstrip().upper()
        if normalized.startswith(("CREATE INDEX", "ANALYZE")):
            ddl.append(normalized.split(maxsplit=1)[0])
        if "FROM ENTITY_TABULAR_CONTRIBUTIONS CONTRIBUTION" in normalized:
            explain_cursor = conn.connection.driver_connection.cursor()
            explain_cursor.execute(
                "EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + statement,
                parameters,
            )
            plans.append(explain_cursor.fetchone()[0][0])
            explain_cursor.close()

    bind = db_session.get_bind()
    event.listen(bind, "before_cursor_execute", capture)
    try:
        hydrate_relationship_target_cursors(
            db_session,
            cursors=[(cursor, mapping)],
            tenant_id=project.tenant_id,
            project_id=project.id,
        )
    finally:
        event.remove(bind, "before_cursor_execute", capture)
        store.close()

    assert ddl == []
    # One bounded identity batch produces one set-based lookup. There is no
    # run-sized temporary table, DDL, COPY, or per-identity query.
    assert sql_statements == 1
    assert len(plans) == 1
    root = plans[0]["Plan"]
    nodes = _plan_nodes(root)
    assert root["Actual Rows"] == _IDENTITIES
    contribution_scans = [
        node for node in nodes if node.get("Relation Name") == "entity_tabular_contributions"
    ]
    assert contribution_scans
    contribution_indexes = {
        node.get("Index Name") for node in contribution_scans if node.get("Index Name")
    }
    entity_scans = [node for node in nodes if node.get("Relation Name") == "entities"]
    assert sum(int(node.get("Rows Removed by Filter", 0)) for node in contribution_scans) <= (
        _IDENTITIES
    )
    assert sum(int(node.get("Heap Fetches", 0)) for node in contribution_scans) <= _IDENTITIES
    assert int(root.get("Shared Read Blocks", 0)) <= max(1_000, _IDENTITIES * 2)
    assert int(root.get("Shared Hit Blocks", 0)) <= max(1_000, _IDENTITIES * 25)
    assert int(root.get("Temp Read Blocks", 0)) == 0
    assert int(root.get("Temp Written Blocks", 0)) == 0
    assert float(plans[0]["Execution Time"]) <= max(500, _IDENTITIES * 0.1)
    print(
        {
            "identities": _IDENTITIES,
            "execution_ms": plans[0]["Execution Time"],
            "planning_ms": plans[0]["Planning Time"],
            "node_types": sorted({str(node["Node Type"]) for node in nodes}),
            "scans": [
                {
                    key: node.get(key)
                    for key in (
                        "Node Type",
                        "Relation Name",
                        "Index Name",
                        "Actual Rows",
                        "Actual Loops",
                        "Rows Removed by Filter",
                    )
                }
                for node in nodes
                if node.get("Relation Name")
            ],
            "shared_hit_blocks": root.get("Shared Hit Blocks", 0),
            "shared_read_blocks": root.get("Shared Read Blocks", 0),
            "temp_read_blocks": root.get("Temp Read Blocks", 0),
            "temp_written_blocks": root.get("Temp Written Blocks", 0),
        }
    )
    # The existing tenant/mapping/row index serves every exact key probe; a
    # second write-amplifying index is unnecessary. Any sort is confined to
    # one row key's small history rather than the complete target mapping.
    assert "ix_entity_tabular_contrib_row" in contribution_indexes
    sort_nodes = [node for node in nodes if node["Node Type"] == "Sort"]
    assert all(int(node.get("Actual Rows", 0)) <= 5 for node in sort_nodes)
    entity_indexes = {
        node.get("Index Name") for node in entity_scans if node.get("Index Name")
    }
    # Endpoint hydration must remain a bounded PK/index probe. A hash join or
    # sequential entity scan scales with the project rather than this batch.
    assert entity_indexes
    assert all(node["Node Type"] not in {"Seq Scan", "Bitmap Heap Scan"} for node in entity_scans)
    assert sum(int(node.get("Actual Loops", 0)) for node in entity_scans) <= _IDENTITIES
