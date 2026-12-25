"""Create one definition from a template payload through its normal service.

A definition copy and an app template install both recreate a template's
definitions in another project. Each function here takes one payload as a
reader in ``readers`` produced it (ids and names already rewritten by the
caller) and creates the row exactly as the kind's own create path does. A
creator that takes ``row_id`` creates its row with that id when given one: the
caller reserved it (``IdMap.reserve``) so content written earlier could name the
row. None of them commits.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session

from backend.core.agent.workflow_automation.function_source_policy import (
    validate_function_import_roots,
    validate_function_package_requirements,
    validate_transform_only_function_source,
)
from backend.core.agent.workflow_automation.generation_functions import _ensure_package_requests
from backend.models.automation import Function, WorkflowAgentTask
from backend.models.knowledge.entity_type_definitions import PROPERTY_TEMPORAL, EntityTypeDefinition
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
from backend.models.workspaces.app import AppWorkspace
from backend.modules.app_workspaces.service import create_app_workspace
from backend.modules.managed_pipelines.definitions.service import create_pipeline_definition
from backend.modules.ontology.entity_types import create_type_definition
from backend.modules.ontology.entity_types.crud import update_type_definition
from backend.modules.ontology.operations import create_operation_type
from backend.modules.ontology.relationship_types import create_relationship_type
from backend.modules.projects.definition_copy.errors import DefinitionCopyError


def create_entity_type(
    session: Session, payload: dict[str, Any], project: Project, actor_id: uuid.UUID | None
) -> EntityTypeDefinition:
    row = create_type_definition(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=payload["name"],
        display_name=payload["display_name"],
        description=payload["description"],
        properties=_temporal_decided(payload["properties"]),
        operational_config=payload["operational_config"],
        geo_binding=payload["geo_binding"],
        geo_track_binding=payload["geo_track_binding"],
        time_binding=payload["time_binding"],
        type_aliases=payload["type_aliases"],
        stratum=payload["stratum"],
        parent_type=payload["parent_type"],
        icon=payload["icon"],
        color=payload["color"],
        created_by=actor_id,
    )
    if payload["summary_card"] or payload["avatar_property"]:
        update_type_definition(
            session,
            type_id=row.id,
            summary_card=payload["summary_card"] or None,
            avatar_property=payload["avatar_property"],
        )
    return row


def _temporal_decided(properties: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The template's properties with every unstated ``temporal`` written out as false.

    A property that never said whether it changes over time holds one flat
    value in the template (``require_temporal_decisions``). The copy keeps that
    meaning explicitly, because the create path refuses a new property that
    leaves it unsaid.
    """
    return [{PROPERTY_TEMPORAL: False, **prop} for prop in properties]


def create_relationship_type_from(
    session: Session, payload: dict[str, Any], project: Project, actor_id: uuid.UUID | None
) -> RelationshipTypeDefinition:
    return create_relationship_type(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=payload["name"],
        display_name=payload["display_name"],
        description=payload["description"],
        from_entity_type=payload["from_entity_type"],
        to_entity_type=payload["to_entity_type"],
        cardinality=payload["cardinality"],
        properties=payload["properties"],
        predicate_aliases=payload["predicate_aliases"],
        qualifier_discriminators=payload["qualifier_discriminators"],
        inference_enabled=payload["inference_enabled"],
        inference_policy=payload["inference_policy"],
        created_by=actor_id,
        from_type_project_id=project.id if payload["same_project_from"] else None,
        to_type_project_id=project.id if payload["same_project_to"] else None,
    )


def create_function_from(
    session: Session,
    payload: dict[str, Any],
    project: Project,
    actor_id: uuid.UUID | None,
    *,
    authored_by: str,
    package_reason: str,
    row_id: uuid.UUID | None = None,
) -> Function:
    """Validated exactly as an operator-authored function is."""
    source_code = payload["source_code"]
    requirements = list(payload["package_requirements"] or [])
    try:
        validate_transform_only_function_source(source_code, index=0)
        validate_function_package_requirements(requirements, index=0)
        validate_function_import_roots(source_code, requirements, index=0)
    except ValueError as exc:
        raise DefinitionCopyError(f"Function {payload['name']!r} is not valid: {exc}") from exc
    function = Function(
        id=row_id or uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=payload["name"],
        description=payload["description"],
        source_code=source_code,
        settings_schema=payload["settings_schema"],
        input_schema=payload["input_schema"],
        output_schema=payload["output_schema"],
        package_requirements=requirements,
        provenance_emitter={},
        ai_provenance={"authored_by": authored_by},
        created_by=actor_id,
    )
    session.add(function)
    session.flush()
    if actor_id is not None:
        _ensure_package_requests(
            session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            actor_id=actor_id,
            requirements=requirements,
            reason=package_reason,
        )
    return function


def create_agent_task_from(
    session: Session,
    payload: dict[str, Any],
    project: Project,
    actor_id: uuid.UUID | None,
    *,
    row_id: uuid.UUID | None = None,
) -> WorkflowAgentTask:
    task = WorkflowAgentTask(
        id=row_id or uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        project_branch_id=None,
        name=payload["name"],
        description=payload["description"],
        goal_prompt=payload["goal_prompt"],
        tool_policy=payload["tool_policy"],
        input_schema=payload["input_schema"],
        output_contract=payload["output_contract"],
        stop_condition=payload["stop_condition"],
        created_by=actor_id,
    )
    session.add(task)
    session.flush()
    return task


def create_pipeline_from(
    session: Session,
    payload: dict[str, Any],
    project: Project,
    actor_id: uuid.UUID | None,
    *,
    row_id: uuid.UUID | None = None,
) -> ManagedPipelineDefinition:
    """A paused pipeline (``triggers_enabled=False``): its owner turns schedules on."""
    nodes = [
        ManagedPipelineNodeSpec(
            node_key=node["node_key"],
            node_type=node["node_type"],
            display_name=node["display_name"],
            config=node["config"],
            dependencies=[
                ManagedPipelineDependencySpec.model_validate(dependency)
                for dependency in node["dependencies"]
            ],
            position=node["position"],
            enabled=node["enabled"],
        )
        for node in payload["nodes"]
    ]
    triggers = [
        ManagedPipelineTriggerSpec(
            trigger_key=trigger["trigger_key"],
            trigger_type=trigger["trigger_type"],
            display_name=trigger["display_name"],
            config=trigger["config"],
            enabled=trigger["enabled"],
        )
        for trigger in payload["triggers"]
    ]
    return create_pipeline_definition(
        session,
        project=project,
        body=ManagedPipelineDefinitionCreate(
            project_id=project.id,
            name=payload["name"],
            description=payload["description"],
            triggers_enabled=False,
            workspace_kind=payload["workspace_kind"],
            retry_policy=payload["retry_policy"],
            freshness_policy=payload["freshness_policy"],
            nodes=nodes,
            triggers=triggers,
        ),
        actor_id=actor_id,
        definition_id=row_id,
    )


def create_operation_type_from(
    session: Session,
    payload: dict[str, Any],
    project: Project,
    actor_id: uuid.UUID | None,
    *,
    row_id: uuid.UUID | None = None,
) -> OntologyOperationTypeDefinition:
    return create_operation_type(
        session,
        project=project,
        name=payload["name"],
        display_name=payload["display_name"],
        target_entity_type=payload["target_entity_type"],
        description=payload["description"],
        parameter_schema=payload["parameter_schema"],
        allowed_source_states=payload["allowed_source_states"],
        resulting_state=payload["resulting_state"],
        approval_policy=payload["approval_policy"],
        side_effect_kind=payload["side_effect_kind"],
        execution_adapter=payload["execution_adapter"],
        adapter_config=payload["adapter_config"],
        effect_schema=payload["effect_schema"],
        actor_id=actor_id,
        operation_type_id=row_id,
    )


def create_app_from(
    session: Session,
    payload: dict[str, Any],
    project: Project,
    actor_id: uuid.UUID | None,
    *,
    row_id: uuid.UUID | None = None,
) -> AppWorkspace:
    return create_app_workspace(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        actor_id=actor_id,
        name=payload["name"],
        description=payload["description"],
        source_files=payload["source_files"],
        source_directories=payload["source_directories"],
        dependencies=payload["dependencies"],
        workspace_id=row_id,
    )
