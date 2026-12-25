"""An app template project and install targets, built through normal services.

The template ("Pipeline CRM") has three entity sockets (``deal``, ``touch``,
``person``) and one relationship socket (``deal_touch``: touch to deal). Its
verbs: ``log_touch`` creates a touch linked to the deal, ``set_follow_up``
moves a deal to ``follow_up`` and writes ``next_action``, a rule proposes
``set_follow_up`` when a deal enters ``open``, a pipeline queries open deals
over 100, a function with no socket names, an agent task whose prompt names
``deal``, a connector with a saved credential, and one app whose source names
the operation types and the template project by id.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlmodel import Session

from backend.core.connectors.security.crypto import encrypt_credentials
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.app_templates import AppTemplate
from backend.models.automation import Function, WorkflowAgentTask
from backend.models.connectors.configs import ConnectorConfig
from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.models.knowledge.operational_rules import OperationalRule
from backend.models.pipelines import (
    ManagedPipelineDefinition,
    ManagedPipelineDefinitionCreate,
    ManagedPipelineNodeSpec,
    ManagedPipelineTriggerSpec,
)
from backend.models.workspaces.app import AppWorkspace
from backend.modules.app_templates import InstallBindings, SocketChoice, publish_template
from backend.modules.app_workspaces.service import DEFAULT_SOURCE_FILES, create_app_workspace
from backend.modules.managed_pipelines.definitions.service import create_pipeline_definition
from backend.modules.ontology import create_relationship_type, create_type_definition
from backend.modules.ontology.operations import create_operation_type
from backend.modules.ontology.rules.authorship import write_operational_rule
from backend.tests.support.definition_copy_world import Org

FUNCTION_SOURCE = "def run(context):\n    return {'outputs': []}\n"
TEMPLATE_NAME = "Pipeline CRM"


def states(*names: str) -> dict[str, Any]:
    return {
        "enabled": True,
        "initial_state": names[0],
        "states": [
            {"name": name, "display_name": name.replace("_", " ").title()} for name in names
        ],
    }


def props(*names: str) -> list[dict[str, Any]]:
    return [{"name": name, "type": "string", "temporal": False} for name in names]


@dataclass
class TemplateApp:
    org: Org
    row: AppTemplate
    log_touch: OntologyOperationTypeDefinition
    set_follow_up: OntologyOperationTypeDefinition
    rule: OperationalRule
    pipeline: ManagedPipelineDefinition
    function: Function
    agent_task: WorkflowAgentTask
    connector: ConnectorConfig
    app: AppWorkspace


def entity_type(
    session: Session,
    org: Org,
    name: str,
    *,
    stratum: str = "operational",
    state_names: tuple[str, ...] = (),
    properties: tuple[str, ...] = (),
    display_name: str | None = None,
    aliases: list[str] | None = None,
) -> None:
    create_type_definition(
        session,
        tenant_id=org.tenant_id,
        project_id=org.project.id,
        name=name,
        display_name=display_name or name.replace("_", " ").title(),
        stratum=stratum,
        operational_config=states(*state_names) if state_names else None,
        properties=props(*properties),
        type_aliases=aliases,
        created_by=org.user.id,
    )


def relationship_type(session: Session, org: Org, name: str, from_type: str, to_type: str) -> None:
    create_relationship_type(
        session,
        tenant_id=org.tenant_id,
        project_id=org.project.id,
        name=name,
        display_name=name.replace("_", " ").title(),
        from_entity_type=from_type,
        to_entity_type=to_type,
        cardinality="many_to_one",
        created_by=org.user.id,
    )


def _operations(
    session: Session, org: Org
) -> tuple[OntologyOperationTypeDefinition, OntologyOperationTypeDefinition]:
    log_touch = create_operation_type(
        session,
        project=org.project,
        name="log_touch",
        display_name="Log touch",
        target_entity_type="deal",
        allowed_source_states=["open"],
        parameter_schema={"type": "object", "properties": {"text": {"type": "string"}}},
        effect_schema={
            "effects": [
                {
                    "kind": "create_entity",
                    "entity_type": "touch",
                    "ref": "touch",
                    "properties": {"note": {"parameter": "text"}},
                },
                {
                    "kind": "create_relationship",
                    "relationship_type": "deal_touch",
                    "from_ref": "created:touch",
                    "to_ref": "target",
                },
            ]
        },
        actor_id=org.user.id,
    )
    set_follow_up = create_operation_type(
        session,
        project=org.project,
        name="set_follow_up",
        display_name="Set follow up",
        target_entity_type="deal",
        resulting_state="follow_up",
        parameter_schema={"type": "object", "properties": {"action": {"type": "string"}}},
        effect_schema={
            "effects": [
                {
                    "kind": "update_target_properties",
                    "properties": {"next_action": {"parameter": "action"}},
                }
            ]
        },
        actor_id=org.user.id,
    )
    return log_touch, set_follow_up


def _pipeline(session: Session, org: Org) -> ManagedPipelineDefinition:
    return create_pipeline_definition(
        session,
        project=org.project,
        actor_id=org.user.id,
        body=ManagedPipelineDefinitionCreate(
            project_id=org.project.id,
            name="Open deal digest",
            triggers_enabled=True,
            nodes=[
                ManagedPipelineNodeSpec(
                    node_key="open_deals",
                    node_type="ontology_query",
                    config={
                        "entity_types": ["deal"],
                        "object_state": {"op": "is", "values": ["open"]},
                        "property_filters": ["amount:gt:100"],
                        "linked_to": {"relationship_type": "deal_touch"},
                    },
                )
            ],
            triggers=[
                ManagedPipelineTriggerSpec(
                    trigger_key="daily",
                    trigger_type="cron",
                    display_name="Daily",
                    config={"schedule": "0 9 * * *", "timezone": "UTC"},
                    enabled=True,
                )
            ],
        ),
    )


def build_template_app(
    session: Session,
    org: Org,
    *,
    visibility: str = "organization",
    extra_source: str = "",
    extra_files: dict[str, str] | None = None,
) -> TemplateApp:
    """The template project with every kind, published as ``Pipeline CRM``."""
    content = build_template_content(
        session, org, extra_source=extra_source, extra_files=extra_files
    )
    with tenant_scope(org.tenant_id):
        row = publish_template(
            session,
            project=org.project,
            name=TEMPLATE_NAME,
            description="Deals, touches and follow ups.",
            visibility=visibility,
            category=None,
            actor_id=org.user.id,
            actor_is_system_admin=visibility == "everyone",
        )
    return TemplateApp(row=row, **content)


def build_template_content(
    session: Session,
    org: Org,
    *,
    extra_source: str = "",
    extra_files: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Every definition of the template project, unpublished, as ``TemplateApp`` fields."""
    with tenant_scope(org.tenant_id), selected_branch_scope(None):
        entity_type(
            session,
            org,
            "deal",
            state_names=("open", "follow_up"),
            properties=("amount", "next_action"),
        )
        entity_type(session, org, "touch", properties=("note",))
        entity_type(session, org, "person", stratum="world")
        relationship_type(session, org, "deal_touch", "touch", "deal")
        log_touch, set_follow_up = _operations(session, org)
        rule = write_operational_rule(
            session,
            project_id=org.project.id,
            tenant_id=org.tenant_id,
            actor_id=org.user.id,
            values={
                "name": "Follow up open deals",
                "entity_type": "deal",
                "trigger_kind": "state_entered",
                "trigger_config": {"state": "open"},
                "condition": {"property": "amount", "op": "gt", "value": 100},
                "operation_type_id": str(set_follow_up.id),
                "parameter_bindings": {"action": {"property": "next_action"}},
            },
        )
        pipeline = _pipeline(session, org)
        function = Function(
            tenant_id=org.tenant_id,
            project_id=org.project.id,
            name="score",
            description="Scores records.",
            source_code=FUNCTION_SOURCE,
            settings_schema={},
            input_schema={},
            output_schema={},
            package_requirements=[],
            created_by=org.user.id,
        )
        agent_task = WorkflowAgentTask(
            tenant_id=org.tenant_id,
            project_id=org.project.id,
            name="summarize",
            description="Summaries.",
            goal_prompt="Summarize each deal and its latest touches.",
            tool_policy={},
            input_schema={},
            output_contract={},
            stop_condition="Every deal has a summary.",
            created_by=org.user.id,
        )
        connector = ConnectorConfig(
            tenant_id=org.tenant_id,
            project_id=org.project.id,
            connector_type="google_drive",
            display_name="CRM Drive",
            credentials_encrypted=encrypt_credentials({"refresh_token": "template-secret"}),
            status="active",
            config_json={},
        )
        session.add_all([function, agent_task, connector])
        session.flush()
        app = create_app_workspace(
            session,
            project_id=org.project.id,
            tenant_id=org.tenant_id,
            actor_id=org.user.id,
            name="Deal board",
            description="Deals and touches.",
            source_files={
                **DEFAULT_SOURCE_FILES,
                "src/ids.ts": (
                    f"export const LOG_TOUCH = '{log_touch.id}';\n"
                    f"export const SET_FOLLOW_UP = '{set_follow_up.id}';\n"
                    f"export const PROJECT = '{org.project.id}';\n"
                    f"{extra_source}"
                ),
                **(extra_files or {}),
            },
        )
        session.flush()
    return {
        "org": org,
        "log_touch": log_touch,
        "set_follow_up": set_follow_up,
        "rule": rule,
        "pipeline": pipeline,
        "function": function,
        "agent_task": agent_task,
        "connector": connector,
        "app": app,
    }


def build_builder_target(
    session: Session,
    org: Org,
    *,
    follow_up: bool = True,
    next_action: bool = True,
) -> None:
    """A target whose own names differ: candidates, touches and ``builder_touch_for``."""
    candidate_states = ("open", "follow_up") if follow_up else ("open",)
    candidate_properties = ("amount", "next_action") if next_action else ("amount",)
    with tenant_scope(org.tenant_id), selected_branch_scope(None):
        entity_type(
            session,
            org,
            "builder_candidate",
            state_names=candidate_states,
            properties=candidate_properties,
            display_name="Deal",
        )
        entity_type(session, org, "builder_touch", properties=("note",), aliases=["touch"])
        relationship_type(session, org, "builder_touch_for", "builder_touch", "builder_candidate")
        session.flush()


def bindings(
    entities: dict[str, dict[str, Any]], relationships: dict[str, dict[str, Any]]
) -> InstallBindings:
    return InstallBindings(
        entity_types={name: SocketChoice(**choice) for name, choice in entities.items()},
        relationship_types={name: SocketChoice(**choice) for name, choice in relationships.items()},
    )


BUILDER_BINDINGS = (
    {
        "deal": {"bind": "builder_candidate"},
        "touch": {"bind": "builder_touch"},
        "person": {"skip": True},
    },
    {"deal_touch": {"bind": "builder_touch_for"}},
)
ADD_ALL = (
    {"deal": {"add": True}, "touch": {"add": True}, "person": {"add": True}},
    {"deal_touch": {"add": True}},
)
