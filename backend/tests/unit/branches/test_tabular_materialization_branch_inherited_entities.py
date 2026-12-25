"""Re-materializing a mapping inside a branch must copy inherited entities.

A coach mapping resolving to entities an earlier Main run had created processed
all 40,623 identities and then died at flush with "cannot mutate a Main resource
from this branch".
"""

from __future__ import annotations

from typing import Any

from sqlmodel import Session, col, select

import backend.modules.ontology.tabular_mapping as tabular_mapping
from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.project_branches import ProjectBranch, ProjectBranchChange
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import EntityTabularContribution, TabularOntologyMapping
from backend.modules.ontology.tabular_mapping import schema_fingerprint
from backend.tests.support.row_stream_helpers import fake_open_row_stream


def test_branch_rerun_updates_a_working_copy_of_the_inherited_entity(
    db_session: Session,
    project: Project,
) -> None:
    table, mapping = _coach_table_and_mapping(db_session, project)
    _materialize_with_rows(
        db_session,
        mapping=mapping,
        table=table,
        rows=[{"coach_id": "C1", "coach_name": "Alpha"}],
    )
    main_entity = db_session.scalars(
        select(Entity).where(
            col(Entity.project_id) == project.id,
            col(Entity.entity_type) == "coach",
        )
    ).one()
    main_entity_id = main_entity.id
    assert main_entity.project_branch_id is None

    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Coach rename branch",
        clock_at=utcnow(),
    )
    db_session.add(branch)
    db_session.commit()

    with project_branch_scope(branch.id):
        _materialize_with_rows(
            db_session,
            mapping=mapping,
            table=table,
            rows=[{"coach_id": "C1", "coach_name": "Alpha Renamed"}],
        )
        visible = list(
            db_session.scalars(
                select(Entity).where(
                    col(Entity.project_id) == project.id,
                    col(Entity.entity_type) == "coach",
                )
            ).all()
        )

    # One row, one entity: a lookup miss on the inherited entity would have
    # created a second one instead of updating the working copy.
    assert len(visible) == 1
    working = visible[0]
    working_id = working.id
    assert working_id != main_entity_id
    assert working.project_branch_id == branch.id
    assert working.canonical_name == "Alpha Renamed"

    db_session.expire_all()
    inherited = db_session.scalars(
        select(Entity)
        .where(col(Entity.id) == main_entity_id)
        .execution_options(include_all_project_branches=True)
    ).one()
    assert inherited.canonical_name == "Alpha"
    assert inherited.project_branch_id is None

    change = db_session.scalars(
        select(ProjectBranchChange)
        .where(ProjectBranchChange.branch_id == branch.id)
        .where(ProjectBranchChange.resource_kind == "entity")
        .where(ProjectBranchChange.logical_resource_id == main_entity_id)
        .execution_options(include_all_project_branches=True)
    ).one()
    assert change.resource_id == working_id


def test_branch_mapping_bulk_inserts_new_entities_and_contributions_in_branch(
    db_session: Session,
    project: Project,
) -> None:
    table, main_mapping = _coach_table_and_mapping(db_session, project)
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="New coach branch",
        clock_at=utcnow(),
    )
    db_session.add(branch)
    db_session.commit()

    with project_branch_scope(branch.id):
        mapping = TabularOntologyMapping(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            datatable_id=table.id,
            version=main_mapping.version + 1,
            status="active",
            name="Branch coaches",
            schema_fingerprint=schema_fingerprint(table),
            mapping_config={**main_mapping.mapping_config, "property_provenance": "none"},
        )
        db_session.add(mapping)
        db_session.commit()
        mapping_id = mapping.id
        _materialize_with_rows(
            db_session,
            mapping=mapping,
            table=table,
            rows=[{"coach_id": "C2", "coach_name": "Beta"}],
        )

    entities = list(
        db_session.scalars(
            select(Entity)
            .where(col(Entity.project_id) == project.id)
            .execution_options(include_all_project_branches=True)
        ).all()
    )
    contributions = list(
        db_session.scalars(
            select(EntityTabularContribution)
            .where(col(EntityTabularContribution.mapping_id) == mapping_id)
            .execution_options(include_all_project_branches=True)
        ).all()
    )
    assert [(entity.canonical_name, entity.project_branch_id) for entity in entities] == [
        ("Beta", branch.id)
    ]
    assert len(contributions) == 1
    assert contributions[0].project_branch_id == branch.id
    change = db_session.scalars(
        select(ProjectBranchChange)
        .where(ProjectBranchChange.branch_id == branch.id)
        .where(ProjectBranchChange.resource_kind == "entity")
    ).one()
    assert change.resource_id == entities[0].id


def _coach_table_and_mapping(
    session: Session,
    project: Project,
) -> tuple[DataTable, TabularOntologyMapping]:
    session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="coach",
            display_name="Coach",
            properties=[],
        )
    )
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Coaches",
        pg_table_name="test_branch_coaches",
        source_path="test://branch/coaches",
        source_filename="coaches.csv",
        columns=[
            {"name": "coach_id", "type": "TEXT"},
            {"name": "coach_name", "type": "TEXT"},
        ],
        row_count=1,
    )
    session.add(table)
    session.commit()
    mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        version=1,
        status="active",
        name="Coach",
        schema_fingerprint=schema_fingerprint(table),
        mapping_config={
            "entity_type": "coach",
            "display_name": "Coach",
            "identity_columns": ["coach_id"],
            "name_column": "coach_name",
            "property_mappings": [],
            "relationship_mappings": [],
            "schema_fingerprint": schema_fingerprint(table),
            "aggregation": "row_per_entity",
        },
    )
    session.add(mapping)
    session.commit()
    return table, mapping


def _materialize_with_rows(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    table: DataTable,
    rows: list[dict[str, Any]],
) -> None:

    project = session.get(Project, table.project_id)
    assert project is not None
    original_read_rows = tabular_mapping.open_row_stream
    tabular_mapping.open_row_stream = fake_open_row_stream(rows)
    try:
        run = tabular_mapping.materialize_tabular_ontology_mapping(
            session,
            mapping=mapping,
            datatable=table,
            tenant_id=table.tenant_id,
            actor_id=project.owner_id,
            allow_stale_schema=True,
        )
    finally:
        tabular_mapping.open_row_stream = original_read_rows
    session.commit()
    assert run.status == "completed", run.failures
