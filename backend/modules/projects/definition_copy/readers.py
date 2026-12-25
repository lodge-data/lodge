"""Readers for the definitions a template project contributes, as plain data.

Each reader returns the main-branch, non-archived rows of one kind in the
template project, as ``Asset`` values that carry exactly the authored fields a
copy or an app template install recreates through the kind's normal service.
Rules and connectors are read only for an app template install; a connector is
read as configuration only, with secrets removed by its type's own schema.
The caller sets the tenant and branch scope (``read_template`` reads inside the
template's own tenant on Main).
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from sqlmodel import Session, col, select

from backend.core.ontology.branch_visibility import main_owned_clause
from backend.models.automation import Function, WorkflowAgentTask
from backend.models.connectors.configs import ConnectorConfig
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.models.knowledge.operational_rules import OperationalRule
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.models.pipelines import (
    ManagedPipelineDefinition,
    ManagedPipelineNode,
    ManagedPipelineTrigger,
)
from backend.models.pipelines.enums import ManagedPipelineNodeType, ManagedPipelineTriggerType
from backend.models.workspaces.app import AppWorkspace
from backend.modules.assets import AssetKind
from backend.modules.library.transfers.configuration import FIELDS, configuration
from backend.modules.managed_pipelines.nodes.types import STEP_OUTPUT_FOLDER_KEY
from backend.modules.projects.definition_copy.errors import DefinitionCopyError
from backend.modules.projects.definition_copy.trigger_scope import scoped_triggers

#: Pipeline steps that only work through a connector the copy does not have.
CONNECTOR_NODE_TYPES = frozenset(
    {ManagedPipelineNodeType.CONNECTOR_SYNC.value, ManagedPipelineNodeType.CONNECTOR_WRITE.value}
)
#: Pipeline triggers that wait on a connector the copy does not have.
CONNECTOR_TRIGGER_TYPES = frozenset(
    {
        ManagedPipelineTriggerType.CONNECTOR_COMPLETION.value,
        ManagedPipelineTriggerType.CONNECTOR_EVENT.value,
    }
)
#: The connector fields an installed connector carries; credentials never cross.
CONNECTOR_FIELDS = ("connector_type", "display_name", "config_json")


@dataclass
class Asset:
    kind: str
    source_id: uuid.UUID
    label: str
    payload: dict[str, Any]
    copy_problems: tuple[str, ...] = ()


def read_entity_types(session: Session, project_id: uuid.UUID) -> list[Asset]:
    rows = session.exec(
        select(EntityTypeDefinition)
        .where(EntityTypeDefinition.project_id == project_id)
        .where(main_owned_clause(EntityTypeDefinition.project_branch_id))
        .where(col(EntityTypeDefinition.deprecated_at).is_(None))
        .order_by(col(EntityTypeDefinition.name))
    ).all()
    return [
        Asset(
            "entity type",
            row.id,
            row.name,
            {
                "name": row.name,
                "display_name": row.display_name,
                "description": row.description,
                "properties": row.properties,
                "operational_config": row.operational_config,
                "geo_binding": row.geo_binding,
                "geo_track_binding": row.geo_track_binding,
                "time_binding": row.time_binding,
                "type_aliases": row.type_aliases,
                "stratum": row.stratum,
                "parent_type": row.parent_type,
                "icon": row.icon,
                "color": row.color,
                "summary_card": row.summary_card,
                "avatar_property": row.avatar_property,
            },
        )
        for row in rows
    ]


def read_relationship_types(
    session: Session, project_id: uuid.UUID, *, defer_problems: bool = False
) -> list[Asset]:
    rows = session.exec(
        select(RelationshipTypeDefinition)
        .where(RelationshipTypeDefinition.project_id == project_id)
        .where(main_owned_clause(RelationshipTypeDefinition.project_branch_id))
        .where(col(RelationshipTypeDefinition.deprecated_at).is_(None))
        .order_by(col(RelationshipTypeDefinition.name))
    ).all()
    assets = []
    for row in rows:
        problems: list[str] = []
        for side in (row.from_type_project_id, row.to_type_project_id):
            if side is not None and side != project_id:
                problems.append(
                    f"Relationship type {row.name!r} links to an entity type in another "
                    "project, so the template cannot be copied. Keep both entity types "
                    "in the template project."
                )
        if problems and not defer_problems:
            raise DefinitionCopyError(problems[0])
        assets.append(
            Asset(
                "relationship type",
                row.id,
                row.name,
                {
                    "name": row.name,
                    "display_name": row.display_name,
                    "description": row.description,
                    "from_entity_type": row.from_entity_type,
                    "to_entity_type": row.to_entity_type,
                    "cardinality": row.cardinality,
                    "properties": row.properties,
                    "predicate_aliases": row.predicate_aliases,
                    "qualifier_discriminators": row.qualifier_discriminators,
                    "inference_enabled": row.inference_enabled,
                    "inference_policy": row.inference_policy,
                    "same_project_from": row.from_type_project_id is not None,
                    "same_project_to": row.to_type_project_id is not None,
                },
                tuple(problems),
            )
        )
    return assets


def read_functions(session: Session, project_id: uuid.UUID) -> list[Asset]:
    rows = session.exec(
        select(Function)
        .where(Function.project_id == project_id)
        .where(main_owned_clause(Function.project_branch_id))
        .where(col(Function.archived_at).is_(None))
        .order_by(col(Function.name))
    ).all()
    return [
        Asset(
            "function",
            row.id,
            row.name,
            {
                "name": row.name,
                "description": row.description,
                "source_code": row.source_code,
                "settings_schema": row.settings_schema,
                "input_schema": row.input_schema,
                "output_schema": row.output_schema,
                "package_requirements": row.package_requirements,
            },
        )
        for row in rows
    ]


def read_agent_tasks(session: Session, project_id: uuid.UUID) -> list[Asset]:
    rows = session.exec(
        select(WorkflowAgentTask)
        .where(WorkflowAgentTask.project_id == project_id)
        .where(main_owned_clause(WorkflowAgentTask.project_branch_id))
        .where(col(WorkflowAgentTask.archived_at).is_(None))
        .order_by(col(WorkflowAgentTask.name))
    ).all()
    return [
        Asset(
            "agent task",
            row.id,
            row.name,
            {
                "name": row.name,
                "description": row.description,
                "goal_prompt": row.goal_prompt,
                "tool_policy": row.tool_policy,
                "input_schema": row.input_schema,
                "output_contract": row.output_contract,
                "stop_condition": row.stop_condition,
            },
        )
        for row in rows
    ]


def read_pipelines(
    session: Session,
    project_id: uuid.UUID,
    drop_connector_steps: bool,
    *,
    defer_problems: bool = False,
) -> list[Asset]:
    rows = session.exec(
        select(ManagedPipelineDefinition)
        .where(ManagedPipelineDefinition.project_id == project_id)
        .where(main_owned_clause(ManagedPipelineDefinition.project_branch_id))
        .where(col(ManagedPipelineDefinition.archived_at).is_(None))
        .order_by(col(ManagedPipelineDefinition.name))
    ).all()
    nodes_of, triggers_of = _steps_of(session, [row.id for row in rows])
    assets = []
    for row in rows:
        nodes = nodes_of[row.id]
        triggers = triggers_of[row.id]
        dropped: set[str] = set()
        if drop_connector_steps:
            dropped = {node.node_key for node in nodes if node.node_type in CONNECTOR_NODE_TYPES}
            if dropped and len(dropped) == len(nodes):
                # Only connector steps: the frozen tables already hold what it synced.
                continue
            nodes = [node for node in nodes if node.node_key not in dropped]
            triggers = [
                trigger
                for trigger in triggers
                if trigger.trigger_type not in CONNECTOR_TRIGGER_TYPES
            ]
        problems: list[str] = []
        if row.output_folder_id is not None:
            problems.append(
                f"Pipeline {row.name!r} writes into a Library folder, and folders are never "
                "copied. Clear its output folder in the template."
            )
        for node in nodes:
            if (node.config or {}).get(STEP_OUTPUT_FOLDER_KEY) is not None:
                problems.append(
                    f"Step {node.display_name or node.node_key!r} of pipeline {row.name!r} "
                    "writes into a Library folder, and folders are never copied. Clear the "
                    "step's output folder in the template."
                )
        if problems and not defer_problems:
            raise DefinitionCopyError(problems[0])
        assets.append(
            Asset(
                "pipeline",
                row.id,
                row.name,
                {
                    "name": row.name,
                    "description": row.description,
                    "workspace_kind": row.workspace_kind,
                    "retry_policy": row.retry_policy,
                    "freshness_policy": row.freshness_policy,
                    "nodes": [
                        {
                            "node_key": node.node_key,
                            "node_type": node.node_type,
                            "display_name": node.display_name,
                            "config": node.config,
                            # A dropped connector step's output is a frozen table now.
                            "dependencies": [
                                dependency
                                for dependency in node.dependencies or []
                                if dependency["node_key"] not in dropped
                            ],
                            "position": node.position,
                            "enabled": node.enabled,
                        }
                        for node in nodes
                    ],
                    "triggers": [
                        {
                            "trigger_key": trigger.trigger_key,
                            "trigger_type": trigger.trigger_type,
                            "display_name": trigger.display_name,
                            "config": config,
                            "enabled": trigger.enabled,
                        }
                        for trigger, config in scoped_triggers(triggers, nodes_of[row.id], dropped)
                    ],
                },
                tuple(problems),
            )
        )
    return assets


def _steps_of(
    session: Session, definition_ids: list[uuid.UUID]
) -> tuple[
    defaultdict[uuid.UUID, list[ManagedPipelineNode]],
    defaultdict[uuid.UUID, list[ManagedPipelineTrigger]],
]:
    """Every step and every trigger of the given pipelines, per pipeline, ordered by key."""
    nodes: defaultdict[uuid.UUID, list[ManagedPipelineNode]] = defaultdict(list)
    triggers: defaultdict[uuid.UUID, list[ManagedPipelineTrigger]] = defaultdict(list)
    if not definition_ids:
        return nodes, triggers
    for node in session.exec(
        select(ManagedPipelineNode)
        .where(col(ManagedPipelineNode.definition_id).in_(definition_ids))
        .order_by(col(ManagedPipelineNode.definition_id), col(ManagedPipelineNode.node_key))
    ).all():
        nodes[node.definition_id].append(node)
    for trigger in session.exec(
        select(ManagedPipelineTrigger)
        .where(col(ManagedPipelineTrigger.definition_id).in_(definition_ids))
        .order_by(
            col(ManagedPipelineTrigger.definition_id), col(ManagedPipelineTrigger.trigger_key)
        )
    ).all():
        triggers[trigger.definition_id].append(trigger)
    return nodes, triggers


def read_operation_types(session: Session, project_id: uuid.UUID) -> list[Asset]:
    rows = session.exec(
        select(OntologyOperationTypeDefinition)
        .where(OntologyOperationTypeDefinition.project_id == project_id)
        .where(main_owned_clause(OntologyOperationTypeDefinition.project_branch_id))
        .where(OntologyOperationTypeDefinition.status == "active")
        .order_by(col(OntologyOperationTypeDefinition.name))
    ).all()
    return [
        Asset(
            "operation type",
            row.id,
            row.name,
            {
                "name": row.name,
                "display_name": row.display_name,
                "description": row.description,
                "target_entity_type": row.target_entity_type,
                "parameter_schema": row.parameter_schema,
                "allowed_source_states": row.allowed_source_states,
                "resulting_state": row.resulting_state,
                "approval_policy": row.approval_policy,
                "side_effect_kind": row.side_effect_kind,
                "execution_adapter": row.execution_adapter,
                "adapter_config": row.adapter_config,
                "effect_schema": row.effect_schema,
            },
        )
        for row in rows
    ]


def read_apps(
    session: Session, project_id: uuid.UUID, app_id: uuid.UUID | None = None
) -> list[Asset]:
    query = (
        select(AppWorkspace)
        .where(AppWorkspace.project_id == project_id)
        .where(main_owned_clause(AppWorkspace.project_branch_id))
        .where(col(AppWorkspace.archived_at).is_(None))
        .order_by(col(AppWorkspace.name))
    )
    if app_id is not None:
        query = query.where(AppWorkspace.id == app_id)
    rows = session.exec(query).all()
    return [
        Asset(
            "app",
            row.id,
            row.name,
            # The authored fields a Library copy of an app carries.
            {field: getattr(row, field) for field in FIELDS[AssetKind.APP_WORKSPACE]},
        )
        for row in rows
    ]


def read_rules(session: Session, project_id: uuid.UUID) -> list[Asset]:
    rows = session.exec(
        select(OperationalRule)
        .where(OperationalRule.project_id == project_id)
        .where(main_owned_clause(OperationalRule.project_branch_id))
        .where(col(OperationalRule.archived_at).is_(None))
        .order_by(col(OperationalRule.name), col(OperationalRule.id))
    ).all()
    return [
        Asset(
            "rule",
            row.id,
            row.name,
            {
                "name": row.name,
                "description": row.description,
                "entity_type": row.entity_type,
                "trigger_kind": row.trigger_kind,
                "trigger_config": row.trigger_config,
                "condition": row.condition,
                "effect_kind": row.effect_kind,
                "operation_type_id": str(row.operation_type_id),
                "parameter_bindings": row.parameter_bindings,
                "severity": row.severity,
            },
        )
        for row in rows
    ]


def read_connectors(session: Session, project_id: uuid.UUID) -> list[Asset]:
    rows = session.exec(
        select(ConnectorConfig)
        .where(ConnectorConfig.project_id == project_id)
        .where(main_owned_clause(ConnectorConfig.project_branch_id))
        .order_by(col(ConnectorConfig.display_name), col(ConnectorConfig.id))
    ).all()
    assets = []
    for row in rows:
        safe: dict[str, Any] = configuration(AssetKind.CONNECTOR, row)
        assets.append(
            Asset(
                "connector",
                row.id,
                row.display_name or row.connector_type,
                {field: safe[field] for field in CONNECTOR_FIELDS},
            )
        )
    return assets
