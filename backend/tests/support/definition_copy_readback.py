"""Read a copied project back for definition-copy tests.

``definition_counts`` counts each kind of definition, ``stored_row_count``
counts a table's stored rows, ``template_ids`` and
``uuids_anywhere`` find every id a copy still carries, and
``copied_definition_content`` gathers all copied content to scan.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session, select

from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.automation import Function
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.models.pipelines import (
    ManagedPipelineRun,
)
from backend.models.pipelines.definitions import ManagedPipelineNode, ManagedPipelineTrigger
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.models.workspaces.app import AppWorkspace
from backend.modules.projects.definition_copy import (
    copy_project_definition,
)
from backend.modules.projects.definition_copy.ids import UUID_RE
from backend.tests.support.definition_copy_world import DEFINITION_MODELS, Org, TemplateWorld

# ---------------------------------------------------------------------------
# Readers
# ---------------------------------------------------------------------------


def project_rows(session: Session, model: type, project_id: uuid.UUID) -> list[Any]:
    return list(session.exec(select(model).where(model.project_id == project_id)).all())


def stored_row_count(session: Session, table: DataTable) -> int:
    """Rows a table holds in storage, read as its own tenant on Main."""
    from backend.core.tables.storage.row_read import read_rows

    with tenant_scope(table.tenant_id), selected_branch_scope(None):
        return len(read_rows(session, table).rows)


def definition_counts(session: Session, project: Project) -> dict[str, int]:
    with tenant_scope(project.tenant_id), selected_branch_scope(None):
        return {
            kind: len(project_rows(session, model, project.id))
            for kind, model in DEFINITION_MODELS.items()
        }


def template_ids(session: Session, project: Project) -> set[uuid.UUID]:
    """Every id the template project owns: the project, its tenant and every definition row."""
    ids = {project.id}
    if project.tenant_id is not None:
        ids.add(project.tenant_id)
    with tenant_scope(project.tenant_id), selected_branch_scope(None):
        for model in (*DEFINITION_MODELS.values(), ManagedPipelineNode, ManagedPipelineTrigger):
            ids.update(row.id for row in project_rows(session, model, project.id))
        ids.update(row.id for row in project_rows(session, ManagedPipelineRun, project.id))
    return ids


def uuids_anywhere(value: Any) -> set[uuid.UUID]:
    found: set[uuid.UUID] = set()

    def visit(item: Any) -> None:
        if isinstance(item, str):
            found.update(uuid.UUID(match) for match in UUID_RE.findall(item))
        elif isinstance(item, dict):
            for key, inner in item.items():
                visit(key)
                visit(inner)
        elif isinstance(item, (list, tuple)):
            for inner in item:
                visit(inner)

    visit(value)
    return found


def copied_definition_content(session: Session, project: Project) -> dict[str, Any]:
    """Every JSON and source value the copy wrote, keyed by where it lives."""
    content: dict[str, Any] = {}
    with tenant_scope(project.tenant_id), selected_branch_scope(None):
        for node in project_rows(session, ManagedPipelineNode, project.id):
            content[f"node {node.node_key}"] = [node.config, node.dependencies]
        for trigger in project_rows(session, ManagedPipelineTrigger, project.id):
            content[f"trigger {trigger.trigger_key}"] = trigger.config
        for mapping in project_rows(session, TabularOntologyMapping, project.id):
            content[f"mapping {mapping.name}"] = [str(mapping.datatable_id), mapping.mapping_config]
        for app in project_rows(session, AppWorkspace, project.id):
            content[f"app {app.name}"] = [app.source_files, app.dependencies]
        for function in project_rows(session, Function, project.id):
            content[f"function {function.name}"] = [
                function.source_code,
                function.settings_schema,
                function.input_schema,
                function.output_schema,
            ]
        for table in project_rows(session, DataTable, project.id):
            content[f"table {table.display_name}"] = [
                table.columns,
                table.expected_schema,
                table.schema_overrides,
                table.producer_ref,
            ]
        for operation in project_rows(session, OntologyOperationTypeDefinition, project.id):
            content[f"operation {operation.name}"] = [
                operation.parameter_schema,
                operation.adapter_config,
                operation.effect_schema,
                operation.approval_policy,
            ]
        for entity_type in project_rows(session, EntityTypeDefinition, project.id):
            content[f"entity type {entity_type.name}"] = [
                entity_type.properties,
                entity_type.operational_config,
                entity_type.summary_card,
            ]
    return content


def by_name(rows: list[Any], attribute: str = "name") -> dict[str, Any]:
    return {getattr(row, attribute): row for row in rows}


def copy_into(session: Session, world: TemplateWorld, target: Org):
    return copy_project_definition(
        session,
        source_project_id=world.org.project.id,
        target_project=target.project,
        actor_id=target.user.id,
    )
