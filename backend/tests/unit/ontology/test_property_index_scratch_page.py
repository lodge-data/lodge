"""Detached property indexing reads the parent run's bounded ledger."""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from sqlalchemy import event
from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.tabular_mapping import schema_fingerprint
from backend.modules.ontology.tabular_mapping.materialization.run_scratch import RunScratch
from backend.modules.ontology.tabular_mapping.property_index_runs import (
    property_index_entity_page,
    schedule_property_index_run,
)

pytestmark = pytest.mark.integration


def test_property_index_page_uses_parent_scratch_without_contribution_scan(
    db_session: Session,
    project: Project,
) -> None:
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Scratch property page",
        pg_table_name=f"scratch_property_{uuid.uuid4().hex[:12]}",
        columns=[{"name": "id", "type": "TEXT"}],
        row_count=2,
    )
    db_session.add(table)
    db_session.flush()
    mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        version=1,
        status="active",
        name="Scratch property page",
        schema_fingerprint=schema_fingerprint(table),
        mapping_config={"entity_type": "fixture", "identity_columns": ["id"]},
    )
    db_session.add(mapping)
    db_session.flush()
    parent = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        schema_fingerprint=mapping.schema_fingerprint,
        status="completed",
    )
    db_session.add(parent)
    db_session.flush()
    entities = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="fixture",
            canonical_name=f"Fixture {index}",
            properties={"label": str(index)},
            created_at=parent.created_at + timedelta(seconds=1 if index == 0 else -1),
        )
        for index in range(2)
    ]
    db_session.add_all(entities)
    db_session.flush()
    scratch = RunScratch(db_session, run_id=parent.id)
    scratch.write_entities(
        [
            {
                "ordinal": index,
                "row_key": f"row-{index}",
                "entity_id": entity.id,
                "contribution_id": uuid.uuid4(),
                "is_new": index == 0,
                "compiled_existing": index == 1,
                "changed": index == 1,
                "property_purged": False,
            }
            for index, entity in enumerate(entities)
        ]
    )
    child = schedule_property_index_run(
        db_session,
        materialization_run=parent,
        rows_total=2,
        scratch_generation=scratch.generation,
    )

    statements: list[str] = []

    def capture_statement(_conn, _cursor, statement, *_args) -> None:
        statements.append(statement)

    event.listen(db_session.bind, "before_cursor_execute", capture_statement)
    try:
        page = property_index_entity_page(db_session, child)
    finally:
        event.remove(db_session.bind, "before_cursor_execute", capture_statement)

    assert page.entity_ids == sorted(entity.id for entity in entities)
    assert page.new_entity_ids == {entities[0].id}
    assert len(statements) == 2
    assert all("entity_tabular_contributions" not in statement for statement in statements)
    assert all("ontology_projection_runs" not in statement for statement in statements)
