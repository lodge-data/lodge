"""Stratum is part of the tabular mapping contract.

Auto-created entity types used to default silently to the world
stratum, which surfaced weeks later as "operation target must be an
operational object" when a workflow tried to act on a process-object
type. Approval now requires the mapping author to declare the stratum
for a type it is about to create, and validation rejects declarations
that contradict the registered type.
"""

# ruff: noqa: F403,F405

from __future__ import annotations

from backend.models.base import utcnow
from backend.modules.ontology.tabular_mapping import (
    generate_tabular_ontology_proposal,
    profile_datatable_for_ontology,
)
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import *  # noqa: F403


def _task_table(db_session: Session, project: Project, name: str = "Tasks") -> DataTable:
    return _datatable(
        db_session,
        project,
        name=name,
        columns=_columns("task_id", "title"),
        pk_columns=["task_id"],
        row_count=1,
    )


def _task_config(table: DataTable, **overrides: Any) -> dict[str, Any]:
    config: dict[str, Any] = {
        "entity_type": "workflow_task",
        "display_name": "Workflow Task",
        "identity_columns": ["task_id"],
        "name_column": "title",
        "property_mappings": [],
        "relationship_mappings": [],
        "schema_fingerprint": schema_fingerprint(table),
    }
    config.update(overrides)
    return config


def test_approval_requires_stratum_for_new_entity_type(
    db_session: Session, project: Project
) -> None:
    table = _task_table(db_session, project)
    proposal = _proposal(db_session, table, _task_config(table))
    with pytest.raises(MappingValidationError, match="declare its stratum"):
        approve_tabular_ontology_proposal(
            db_session,
            proposal=proposal,
            datatable=table,
            tenant_id=project.tenant_id,
            actor_id=None,
        )


def test_approval_creates_type_with_declared_stratum(
    db_session: Session, project: Project
) -> None:
    table = _task_table(db_session, project, name="Tasks Op")
    proposal = _proposal(db_session, table, _task_config(table, stratum="operational"))
    mapping = approve_tabular_ontology_proposal(
        db_session,
        proposal=proposal,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
    )
    db_session.commit()
    assert mapping.status == "active"
    type_def = db_session.scalar(
        select(EntityTypeDefinition).where(
            col(EntityTypeDefinition.project_id) == project.id,
            col(EntityTypeDefinition.name) == "workflow_task",
        )
    )
    assert type_def is not None
    assert type_def.stratum == "operational"


def test_approval_rejects_invalid_stratum(db_session: Session, project: Project) -> None:
    table = _task_table(db_session, project, name="Tasks Bad")
    proposal = _proposal(db_session, table, _task_config(table, stratum="ethereal"))
    with pytest.raises(MappingValidationError, match="is invalid"):
        approve_tabular_ontology_proposal(
            db_session,
            proposal=proposal,
            datatable=table,
            tenant_id=project.tenant_id,
            actor_id=None,
        )


def test_validation_rejects_stratum_contradicting_registered_type(
    db_session: Session, project: Project
) -> None:
    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["workflow_task"],
    )
    type_def = db_session.scalar(
        select(EntityTypeDefinition).where(
            col(EntityTypeDefinition.project_id) == project.id,
            col(EntityTypeDefinition.name) == "workflow_task",
        )
    )
    type_def.stratum = "operational"
    db_session.add(type_def)
    db_session.commit()
    table = _task_table(db_session, project, name="Tasks Mismatch")
    with pytest.raises(MappingValidationError, match="registered as 'operational'"):
        validate_tabular_ontology_mapping(
            db_session,
            datatable=table,
            tenant_id=project.tenant_id,
            mapping_config=_task_config(table, stratum="world"),
        )


def test_existing_type_needs_no_declaration(db_session: Session, project: Project) -> None:
    """Back-compat: stored configs without a stratum keep validating as
    long as the type already exists - the requirement bites only at the
    moment a type would be created."""
    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["workflow_task"],
    )
    table = _task_table(db_session, project, name="Tasks Legacy")
    validation = validate_tabular_ontology_mapping(
        db_session,
        datatable=table,
        tenant_id=project.tenant_id,
        mapping_config=_task_config(table),
    )
    assert validation.entity_type == "workflow_task"


def test_undeprecate_rejects_contradicting_stratum(
    db_session: Session, project: Project
) -> None:
    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["workflow_task"],
    )
    type_def = db_session.scalar(
        select(EntityTypeDefinition).where(
            col(EntityTypeDefinition.project_id) == project.id,
            col(EntityTypeDefinition.name) == "workflow_task",
        )
    )
    type_def.stratum = "operational"
    type_def.deprecated_at = utcnow()
    db_session.add(type_def)
    db_session.commit()
    table = _task_table(db_session, project, name="Tasks Undep")
    proposal = _proposal(db_session, table, _task_config(table, stratum="world"))
    with pytest.raises(MappingValidationError, match="exists .deprecated. with stratum"):
        approve_tabular_ontology_proposal(
            db_session,
            proposal=proposal,
            datatable=table,
            tenant_id=project.tenant_id,
            actor_id=None,
        )


def test_generated_proposal_suggests_registered_stratum_for_existing_type(
    db_session: Session, project: Project
) -> None:
    """An unedited rule-generated proposal against an existing operational
    type must approve: the proposer suggests the REGISTERED stratum, not
    a blind 'world'."""
    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["workflow_task"],
    )
    type_def = db_session.scalar(
        select(EntityTypeDefinition).where(
            col(EntityTypeDefinition.project_id) == project.id,
            col(EntityTypeDefinition.name) == "workflow_task",
        )
    )
    type_def.stratum = "operational"
    db_session.add(type_def)
    db_session.commit()
    # "Workflow Task" slugs to workflow_task, hitting the existing type.
    table = _datatable(
        db_session,
        project,
        name="Workflow Task",
        columns=_columns("task_id", "title"),
        pk_columns=["task_id"],
        row_count=1,
    )
    profile = profile_datatable_for_ontology(
        db_session, datatable=table, tenant_id=project.tenant_id
    )
    proposal = generate_tabular_ontology_proposal(
        db_session,
        datatable=table,
        profile=profile,
        tenant_id=project.tenant_id,
        actor_id=None,
    )
    assert proposal.mapping_config.get("stratum") == "operational"
    mapping = approve_tabular_ontology_proposal(
        db_session,
        proposal=proposal,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
    )
    db_session.commit()
    assert mapping.status == "active"
