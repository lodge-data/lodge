"""A template project for definition-copy tests, built through normal services.

The template holds entity and relationship types, two tables with rows, two
mappings (one names the other), a function, two pipelines (one scheduled), an
operation type and an app whose source names template ids. The helpers read a
copied project back so a test can check it carries every definition, no rows,
and no id that points into the template.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

import pandas as pd
from sqlmodel import Session

from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.tables.ingestion.core import create_table_from_dataframe
from backend.models.access.users import User
from backend.models.automation import Function, WorkflowAgentTask
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.models.pipelines import (
    ManagedPipelineDefinition,
    ManagedPipelineDefinitionCreate,
    ManagedPipelineDependencySpec,
    ManagedPipelineNodeSpec,
    ManagedPipelineTriggerSpec,
)
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.models.workspaces.app import AppWorkspace
from backend.modules.app_workspaces.service import DEFAULT_SOURCE_FILES, create_app_workspace
from backend.modules.managed_pipelines.definitions.service import create_pipeline_definition
from backend.modules.ontology import create_relationship_type, create_type_definition
from backend.modules.ontology.operations import create_operation_type
from backend.modules.ontology.tabular_mapping.service import create_manual_tabular_mapping
from backend.modules.tenants.service import create_tenant

SUPPLIER_ROWS = pd.DataFrame(
    {"supplier_id": ["s1", "s2"], "supplier_name": ["Acme Metals", "Birch Freight"]}
)
SHIPMENT_ROWS = pd.DataFrame(
    {
        "shipment_ref": ["sh-1", "sh-2", "sh-3"],
        "supplier_id": ["s1", "s1", "s2"],
        "weight_kg": [12.5, 40.0, 7.25],
        "pieces": [3, 10, 1],
    }
)
FUNCTION_SOURCE = "def run(context):\n    return {'outputs': []}\n"
DAILY_CRON = {"schedule": "0 9 * * *", "timezone": "UTC"}
SCORING_PIPELINE = "Shipment scoring"
ONTOLOGY_PIPELINE = "Shipment ontology"
EXPECTED_CREATED = {
    "entity_types": 3,
    "relationship_types": 1,
    "functions": 1,
    "tables": 2,
    "mappings": 2,
    "pipelines": 2,
    "operation_types": 1,
    "apps": 1,
}
#: Definition rows a copy may create in its target project, by kind.
DEFINITION_MODELS: dict[str, type] = {
    "entity_types": EntityTypeDefinition,
    "relationship_types": RelationshipTypeDefinition,
    "functions": Function,
    "agent_tasks": WorkflowAgentTask,
    "tables": DataTable,
    "mappings": TabularOntologyMapping,
    "pipelines": ManagedPipelineDefinition,
    "operation_types": OntologyOperationTypeDefinition,
    "apps": AppWorkspace,
}


@dataclass
class Org:
    tenant_id: uuid.UUID
    user: User
    project: Project


@dataclass
class TemplateWorld:
    org: Org
    supplier_type: EntityTypeDefinition
    shipment_type: EntityTypeDefinition
    suppliers: DataTable
    shipments: DataTable
    suppliers_mapping: TabularOntologyMapping
    shipments_mapping: TabularOntologyMapping
    function: Function
    scoring: ManagedPipelineDefinition
    ontology: ManagedPipelineDefinition
    extra_ids: set[uuid.UUID] = field(default_factory=set)


# ---------------------------------------------------------------------------
# Builders
# ---------------------------------------------------------------------------


def make_org(session: Session, label: str) -> Org:
    """A tenant, its admin and a project, created the way provisioning does."""
    suffix = uuid.uuid4().hex[:8]
    tenant = create_tenant(session, name=f"{label} {suffix}", slug=f"{label.lower()}-{suffix}")
    with tenant_scope(tenant.id):
        user = User(
            email=f"{label.lower()}-{suffix}@example.com",
            display_name=f"{label} admin",
            is_admin=True,
            is_active=True,
            auth_provider="local",
            tenant_id=tenant.id,
        )
        session.add(user)
        session.flush()
        project = Project(
            name=f"{label} project",
            description=f"{label} description",
            owner_id=user.id,
            tenant_id=tenant.id,
        )
        session.add(project)
        session.flush()
    return Org(tenant_id=tenant.id, user=user, project=project)


def _table(session: Session, project: Project, name: str, rows: pd.DataFrame) -> DataTable:
    return create_table_from_dataframe(
        session,
        project.id,
        display_name=name,
        df=rows.copy(),
        source_filename=f"{name.lower()}.csv",
    )


def _ontology(session: Session, org: Org) -> tuple[EntityTypeDefinition, EntityTypeDefinition]:
    project = org.project
    create_type_definition(
        session,
        tenant_id=org.tenant_id,
        project_id=project.id,
        name="organization",
        display_name="Organization",
    )
    supplier = create_type_definition(
        session,
        tenant_id=org.tenant_id,
        project_id=project.id,
        name="supplier",
        display_name="Supplier",
        parent_type="organization",
        created_by=org.user.id,
    )
    shipment = create_type_definition(
        session,
        tenant_id=org.tenant_id,
        project_id=project.id,
        name="shipment",
        display_name="Shipment",
        stratum="operational",
        operational_config={
            "enabled": True,
            "initial_state": "open",
            "states": [{"name": "open", "display_name": "Open"}],
        },
        created_by=org.user.id,
    )
    create_relationship_type(
        session,
        tenant_id=org.tenant_id,
        project_id=project.id,
        name="shipped_by",
        display_name="Shipped by",
        from_entity_type="shipment",
        to_entity_type="supplier",
        cardinality="many_to_one",
        created_by=org.user.id,
    )
    session.flush()
    return supplier, shipment


def _mappings(
    session: Session, org: Org, suppliers: DataTable, shipments: DataTable
) -> tuple[TabularOntologyMapping, TabularOntologyMapping]:
    project = org.project
    suppliers_mapping = create_manual_tabular_mapping(
        session,
        datatable=suppliers,
        project_id=project.id,
        tenant_id=org.tenant_id,
        actor_id=org.user.id,
        mapping_config={
            "entity_type": "supplier",
            "identity_columns": ["supplier_id"],
            "name_column": "supplier_name",
            "property_mappings": [],
            "relationship_mappings": [],
        },
        title="Suppliers",
        proposed_by="test",
    )
    shipments_mapping = create_manual_tabular_mapping(
        session,
        datatable=shipments,
        project_id=project.id,
        tenant_id=org.tenant_id,
        actor_id=org.user.id,
        mapping_config={
            "entity_type": "shipment",
            "identity_columns": ["shipment_ref"],
            "name_column": "shipment_ref",
            "property_mappings": [
                {"column": "weight_kg", "property": "weight_kg"},
                {"column": "pieces", "property": "pieces"},
            ],
            "relationship_mappings": [
                {
                    "relationship_type": "shipped_by",
                    "source_columns": ["supplier_id"],
                    "target_mapping_id": str(suppliers_mapping.id),
                    "target_identity_columns": ["supplier_id"],
                }
            ],
        },
        title="Shipments",
        proposed_by="test",
    )
    return suppliers_mapping, shipments_mapping


def _function(session: Session, org: Org) -> Function:
    function = Function(
        tenant_id=org.tenant_id,
        project_id=org.project.id,
        name="Score shipments",
        description="Scores each shipment.",
        source_code=FUNCTION_SOURCE,
        settings_schema={},
        input_schema={},
        output_schema={},
        package_requirements=[],
        created_by=org.user.id,
    )
    session.add(function)
    session.flush()
    return function


def _scoring_pipeline(
    session: Session,
    org: Org,
    *,
    function: Function,
    shipments: DataTable,
    settings_payload: dict[str, Any],
) -> ManagedPipelineDefinition:
    """A non-AI pipeline on a daily schedule: a function step, then a table refresh."""
    return create_pipeline_definition(
        session,
        project=org.project,
        actor_id=org.user.id,
        body=ManagedPipelineDefinitionCreate(
            project_id=org.project.id,
            name=SCORING_PIPELINE,
            triggers_enabled=True,
            nodes=[
                ManagedPipelineNodeSpec(
                    node_key="score",
                    node_type="function_run",
                    config={
                        "function_id": str(function.id),
                        "static_input_assets": [
                            {"asset_kind": "datatable", "asset_id": str(shipments.id)}
                        ],
                        "settings": settings_payload,
                    },
                ),
                ManagedPipelineNodeSpec(
                    node_key="refresh",
                    node_type="datatable_materialization",
                    config={"datatable_id": str(shipments.id), "mode": "reference"},
                    dependencies=[ManagedPipelineDependencySpec(node_key="score")],
                ),
            ],
            triggers=[
                ManagedPipelineTriggerSpec(
                    trigger_key="daily",
                    trigger_type="cron",
                    display_name="Daily",
                    config=DAILY_CRON,
                    enabled=True,
                )
            ],
        ),
    )


def _ontology_pipeline(
    session: Session, org: Org, *, function: Function, tables: list[DataTable]
) -> ManagedPipelineDefinition:
    """An AI pipeline: applying mappings queues entity resolution."""
    return create_pipeline_definition(
        session,
        project=org.project,
        actor_id=org.user.id,
        body=ManagedPipelineDefinitionCreate(
            project_id=org.project.id,
            name=ONTOLOGY_PIPELINE,
            triggers_enabled=True,
            nodes=[
                ManagedPipelineNodeSpec(
                    node_key="prepare",
                    node_type="function_run",
                    config={"function_id": str(function.id)},
                ),
                ManagedPipelineNodeSpec(
                    node_key="map",
                    node_type="datatable_materialization",
                    config={
                        "mode": "apply_mapping",
                        "datatable_ids": [str(table.id) for table in tables],
                    },
                    dependencies=[ManagedPipelineDependencySpec(node_key="prepare")],
                ),
            ],
        ),
    )


def build_template(
    session: Session,
    org: Org,
    *,
    extra_settings: dict[str, Any] | None = None,
) -> TemplateWorld:
    """The full template project. ``extra_settings`` lands in the scoring step's settings."""
    with tenant_scope(org.tenant_id), selected_branch_scope(None):
        supplier_type, shipment_type = _ontology(session, org)
        suppliers = _table(session, org.project, "Suppliers", SUPPLIER_ROWS)
        shipments = _table(session, org.project, "Shipments", SHIPMENT_ROWS)
        suppliers_mapping, shipments_mapping = _mappings(session, org, suppliers, shipments)
        function = _function(session, org)
        scoring = _scoring_pipeline(
            session,
            org,
            function=function,
            shipments=shipments,
            settings_payload={
                "entity_type_id": str(shipment_type.id),
                "supplier_table_id": str(suppliers.id),
                **(extra_settings or {}),
            },
        )
        ontology = _ontology_pipeline(
            session, org, function=function, tables=[suppliers, shipments]
        )
        create_operation_type(
            session,
            project=org.project,
            name="flag_shipment",
            display_name="Flag shipment",
            target_entity_type="shipment",
            approval_policy={"requires_approval": False, "allow_auto_execute": True},
            execution_adapter="noop",
            actor_id=org.user.id,
        )
        create_app_workspace(
            session,
            project_id=org.project.id,
            tenant_id=org.tenant_id,
            actor_id=org.user.id,
            name="Shipment board",
            description="Shipments by supplier.",
            source_files={
                **DEFAULT_SOURCE_FILES,
                "src/ids.ts": (
                    f"export const SHIPMENTS_TABLE = '{shipments.id}';\n"
                    f"export const SHIPMENT_TYPE = '{shipment_type.id}';\n"
                    f"export const SCORING_PIPELINE = '{scoring.id}';\n"
                    f"export const SHIPMENTS_MAPPING = '{shipments_mapping.id}';\n"
                ),
            },
        )
        session.flush()
    return TemplateWorld(
        org=org,
        supplier_type=supplier_type,
        shipment_type=shipment_type,
        suppliers=suppliers,
        shipments=shipments,
        suppliers_mapping=suppliers_mapping,
        shipments_mapping=shipments_mapping,
        function=function,
        scoring=scoring,
        ontology=ontology,
    )
