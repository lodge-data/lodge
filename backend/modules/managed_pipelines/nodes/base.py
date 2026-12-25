"""Static managed-pipeline node definitions."""

from __future__ import annotations

from backend.models.pipelines import ManagedPipelineNodeType
from backend.modules.assets import AssetKind
from backend.modules.managed_pipelines.nodes.analytics import ANALYTICS_NODE_DEFINITIONS
from backend.modules.managed_pipelines.nodes.apply_mapping import APPLY_MAPPING_NODE
from backend.modules.managed_pipelines.nodes.connector_write import CONNECTOR_WRITE_NODE
from backend.modules.managed_pipelines.nodes.constants import (
    COMMON_UPSTREAM_OPTIONAL,
    NODE_PROGRESS_EVENT,
    PRIMITIVE_ASSET_BUNDLE,
    UPSTREAM_NODE_FIELD_SCHEMA,
    UUID_FIELD_SCHEMA,
)
from backend.modules.managed_pipelines.nodes.enrichment import (
    ENRICHMENT_NODE_DEFINITIONS,
)
from backend.modules.managed_pipelines.nodes.model_predict import MODEL_PREDICT_NODE
from backend.modules.managed_pipelines.nodes.model_training import MODEL_TRAINING_NODE_DEFINITIONS
from backend.modules.managed_pipelines.nodes.notification import NOTIFICATION_DRAFT_SCHEMA
from backend.modules.managed_pipelines.nodes.ontology_writeback import (
    PROPERTY_WRITEBACK_NODE_DEFINITIONS,
)
from backend.modules.managed_pipelines.nodes.operation_graph import (
    OPERATION_GRAPH_NODE_DEFINITIONS,
)
from backend.modules.managed_pipelines.nodes.types import (
    PipelineNodeDefinition,
    PipelineNodePort,
)
from backend.modules.managed_pipelines.nodes.video_markers import VIDEO_MARKERS_NODE_DEFINITIONS
from backend.modules.managed_pipelines.typed_io import UPSTREAM_KEY

BASE_NODE_DEFINITIONS: tuple[PipelineNodeDefinition, ...] = (
    CONNECTOR_WRITE_NODE,
    MODEL_PREDICT_NODE,
    PipelineNodeDefinition(
        key="agent:task",
        node_type=ManagedPipelineNodeType.AGENT_RUN.value,
        category="agent",
        label="Agent task",
        description=(
            "Run a durable Lodge agent goal with explicit context, tool policy, "
            "stop condition, and audited transcript."
        ),
        icon="bot",
        color="amber",
        draft_config_schema={
            "type": "object",
            "properties": {
                "agent_task_id": {
                    "type": "string",
                    "format": "uuid",
                    "title": "Agent task",
                    "x-lodge-picker": "agent_task",
                    "description": (
                        "What the agent should do each run. Write the goal "
                        "right here - inputs arrive automatically from "
                        "whatever you wire into this step."
                    ),
                },
                "settings": {"type": "object"},
                "output_name": {
                    "type": "string",
                    "title": "Output name",
                    "description": "Label for the task output bundle.",
                },
                "row_output_role": {
                    "type": "string",
                    "title": "Typed row output role",
                    "description": (
                        "Stable role for CSV/JSON rows passed to another agent or "
                        "governed action. Action-bound chains preserve row identity."
                    ),
                },
            },
            "required": ["agent_task_id"],
        },
        executable_required_config=frozenset({"agent_task_id"}),
        optional_config=frozenset(
            {
                "settings",
                "prompt_overrides",
                "output_name",
                "row_output_role",
                "published_only",
                "static_input_assets",
            }
        )
        | COMMON_UPSTREAM_OPTIONAL,
        default_config={"settings": {}},
        input_ports=(
            PipelineNodePort(
                key="inputs",
                label="Pipeline context",
                asset_kind=PRIMITIVE_ASSET_BUNDLE,
                direction="input",
                cardinality="many",
                required=False,
            ),
            PipelineNodePort(
                key="tables",
                label="Input tables",
                asset_kind=AssetKind.DATATABLE.value,
                direction="input",
                cardinality="many",
                required=False,
            ),
            PipelineNodePort(
                key="documents",
                label="Input documents",
                asset_kind=AssetKind.DOCUMENT.value,
                direction="input",
                cardinality="many",
                required=False,
            ),
            PipelineNodePort(
                key="document_workspaces",
                label="Input documents",
                asset_kind=AssetKind.DOCUMENT_WORKSPACE.value,
                direction="input",
                cardinality="many",
                required=False,
            ),
        ),
        output_ports=(
            PipelineNodePort(
                key="outputs",
                label="Agent outputs",
                asset_kind=PRIMITIVE_ASSET_BUNDLE,
                direction="output",
                cardinality="many",
            ),
        ),
        emitted_events=("agent_task.manifest",),
        progress_events=(NODE_PROGRESS_EVENT,),
        materialized_asset_kinds=(AssetKind.CONVERSATION.value,),
        runtime_handler="agent_run",
    ),
    PipelineNodeDefinition(
        key="function",
        node_type=ManagedPipelineNodeType.FUNCTION_RUN.value,
        category="function",
        label="Function",
        description=(
            "Run governed agent-authored Python through a strict settings, input, "
            "and output manifest interface."
        ),
        icon="code",
        color="emerald",
        draft_config_schema={
            "type": "object",
            "properties": {
                "function_id": {
                    "type": "string",
                    "format": "uuid",
                    "title": "Function",
                    "x-lodge-picker": "function",
                    "description": (
                        "Which governed Python Function this step runs. "
                        "Author new ones right here or let the agent draft "
                        "them; both go through the same review."
                    ),
                },
                "published_only": {
                    "type": "boolean",
                    "default": True,
                    "title": "Approved versions only",
                    "description": (
                        "Only run the Function once its source has been reviewed and approved."
                    ),
                },
                "settings": {"type": "object"},
                "static_input_assets": {"type": "array", "items": {"type": "object"}},
            },
            "required": ["function_id"],
        },
        executable_required_config=frozenset({"function_id"}),
        optional_config=frozenset({"settings", "published_only", "static_input_assets"})
        | COMMON_UPSTREAM_OPTIONAL,
        default_config={"published_only": True, "settings": {}},
        input_ports=(
            PipelineNodePort(
                key="inputs",
                label="Upstream assets",
                asset_kind=PRIMITIVE_ASSET_BUNDLE,
                direction="input",
                cardinality="many",
                required=False,
            ),
            PipelineNodePort(
                key="tables",
                label="Input tables",
                asset_kind=AssetKind.DATATABLE.value,
                direction="input",
                cardinality="many",
                required=False,
            ),
            PipelineNodePort(
                key="documents",
                label="Input documents",
                asset_kind=AssetKind.DOCUMENT.value,
                direction="input",
                cardinality="many",
                required=False,
            ),
            PipelineNodePort(
                key="document_workspaces",
                label="Input documents",
                asset_kind=AssetKind.DOCUMENT_WORKSPACE.value,
                direction="input",
                cardinality="many",
                required=False,
            ),
        ),
        output_ports=(
            PipelineNodePort(
                key="outputs",
                label="Generated assets",
                asset_kind=PRIMITIVE_ASSET_BUNDLE,
                direction="output",
                cardinality="many",
            ),
        ),
        emitted_events=("function.manifest",),
        progress_events=(NODE_PROGRESS_EVENT,),
        materialized_asset_kinds=(
            AssetKind.DATATABLE.value,
            AssetKind.DOCUMENT_WORKSPACE.value,
            "file",
        ),
        runtime_handler="function_run",
    ),
    *OPERATION_GRAPH_NODE_DEFINITIONS,
    *ENRICHMENT_NODE_DEFINITIONS,
    *PROPERTY_WRITEBACK_NODE_DEFINITIONS,
    *VIDEO_MARKERS_NODE_DEFINITIONS,
    *MODEL_TRAINING_NODE_DEFINITIONS,
    *ANALYTICS_NODE_DEFINITIONS,
    PipelineNodeDefinition(
        key="datatable:materialize",
        node_type=ManagedPipelineNodeType.DATATABLE_MATERIALIZATION.value,
        category="output",
        label="DataTable materialization",
        description="Refresh or materialize a selected DataTable as a pipeline step.",
        icon="database",
        color="cyan",
        draft_config_schema={
            "type": "object",
            "properties": {
                "datatable_id": {
                    **UUID_FIELD_SCHEMA,
                    "title": "DataTable",
                    "x-lodge-picker": "datatable",
                    "description": (
                        "Existing DataTable to materialize. Leave empty when using "
                        "an upstream function output."
                    ),
                },
                UPSTREAM_KEY: UPSTREAM_NODE_FIELD_SCHEMA,
                "mode": {
                    "type": "string",
                    "title": "Mode",
                    "description": "Materialization mode recorded for lineage.",
                    "default": "reference",
                },
            },
        },
        optional_config=frozenset({"datatable_id", "mode", UPSTREAM_KEY}),
        input_ports=(
            PipelineNodePort(
                key="source",
                label="Source table",
                asset_kind=AssetKind.DATATABLE.value,
                direction="input",
                required=False,
            ),
        ),
        output_ports=(
            PipelineNodePort(
                key="table",
                label="DataTable",
                asset_kind=AssetKind.DATATABLE.value,
                direction="output",
            ),
        ),
        emitted_events=("datatable.materialized",),
        progress_events=(NODE_PROGRESS_EVENT,),
        materialized_asset_kinds=(AssetKind.DATATABLE.value,),
        runtime_handler="datatable_materialization",
    ),
    APPLY_MAPPING_NODE,
    PipelineNodeDefinition(
        key="quality:check",
        node_type=ManagedPipelineNodeType.QUALITY_CHECK.value,
        category="quality",
        label="Quality check",
        description="Run a saved data quality rule.",
        icon="sparkles",
        color="slate",
        draft_config_schema={
            "type": "object",
            "properties": {
                "rule_id": {
                    **UUID_FIELD_SCHEMA,
                    "title": "Quality rule",
                    "x-lodge-picker": "quality_rule",
                    "description": "The saved rule this step checks.",
                },
            },
            "required": ["rule_id"],
        },
        executable_required_config=frozenset({"rule_id"}),
        optional_config=frozenset({"required"}),
        runtime_handler="quality_check",
        progress_events=(NODE_PROGRESS_EVENT,),
    ),
    PipelineNodeDefinition(
        key="notification:channel",
        node_type=ManagedPipelineNodeType.NOTIFICATION.value,
        category="notification",
        label="Notification",
        description="Send a configured alert notification.",
        icon="bell",
        color="slate",
        draft_config_schema=NOTIFICATION_DRAFT_SCHEMA,
        executable_required_config=frozenset(),
        optional_config=frozenset(
            {
                "channel_id",
                "severity",
                "message_template",
                "subject",
                "delivery_destination",
                "destination",
                "copy_recipients",
                "from_address",
                "reply_to",
                "provider",
                "connector_id",
                "configuration_required",
                "missing_config",
                "review_required",
                UPSTREAM_KEY,
            }
        ),
        runtime_handler="notification",
        progress_events=(NODE_PROGRESS_EVENT,),
    ),
    PipelineNodeDefinition(
        key="webhook:external",
        node_type=ManagedPipelineNodeType.EXTERNAL_WEBHOOK.value,
        category="notification",
        label="External webhook",
        description="Call a configured webhook subscription.",
        icon="webhook",
        color="slate",
        draft_config_schema={
            "type": "object",
            "properties": {
                "webhook_subscription_id": {
                    **UUID_FIELD_SCHEMA,
                    "title": "Webhook",
                    "x-lodge-picker": "webhook_subscription",
                    "description": "The webhook this step calls.",
                },
                "review_required": {
                    "type": "boolean",
                    "default": True,
                    "title": "Review before sending",
                },
                UPSTREAM_KEY: {"type": "string"},
            },
            "required": ["webhook_subscription_id"],
        },
        executable_required_config=frozenset({"webhook_subscription_id"}),
        optional_config=frozenset({"event_payload_template", "review_required", UPSTREAM_KEY}),
        runtime_handler="external_webhook",
        progress_events=(NODE_PROGRESS_EVENT,),
    ),
)


def base_definition_for_node_type(node_type: str) -> PipelineNodeDefinition | None:
    for definition in BASE_NODE_DEFINITIONS:
        if definition.node_type == node_type:
            return definition
    if node_type == ManagedPipelineNodeType.CONNECTOR_SYNC.value:
        return PipelineNodeDefinition(
            key="connector",
            node_type=node_type,
            category="connector",
            label="Connector",
            description="Pipeline-owned connector node.",
            icon="plug",
            color="sky",
            draft_config_schema={"type": "object", "properties": {}},
            executable_required_config=frozenset({"connector_id"}),
            step_asset=("connector", "connector_id"),
            optional_config=frozenset(
                {
                    "connector_type",
                    "connector_config",
                    "stream_names",
                    "sync_mode",
                    "dispatch_mode",
                    "skip_border_ontology",
                }
            )
            | COMMON_UPSTREAM_OPTIONAL,
            progress_events=(NODE_PROGRESS_EVENT,),
            materialized_asset_kinds=(AssetKind.DATATABLE.value, AssetKind.DOCUMENT.value),
            runtime_handler="connector_sync",
        )
    if node_type == ManagedPipelineNodeType.TRANSFORM_RUN.value:
        return PipelineNodeDefinition(
            key="transform",
            node_type=node_type,
            category="transform",
            label="Transform",
            description="Pipeline transform node.",
            icon="transform",
            color="violet",
            draft_config_schema={"type": "object", "properties": {}},
            executable_required_config=frozenset({"transform_id"}),
            step_asset=("transform", "transform_id"),
            optional_config=frozenset(
                {
                    "operation_kind",
                    "transform_kind",
                    "published_only",
                    "downstream_policy",
                    "operation_config_overrides",
                }
            )
            | COMMON_UPSTREAM_OPTIONAL,
            progress_events=(NODE_PROGRESS_EVENT,),
            materialized_asset_kinds=(AssetKind.DATATABLE.value,),
            runtime_handler="transform_run",
        )
    return None


def all_base_node_types() -> frozenset[str]:
    return frozenset(node_type.value for node_type in ManagedPipelineNodeType)


__all__ = [
    "BASE_NODE_DEFINITIONS",
    "all_base_node_types",
    "base_definition_for_node_type",
]
