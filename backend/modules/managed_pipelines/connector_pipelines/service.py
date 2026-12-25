"""Managed-pipeline edits that name a connection explicitly."""

from __future__ import annotations

import uuid
from typing import Any, Optional

from sqlmodel import Session, select

from backend.core.middleware.library_context import (
    library_destination_scope,
    library_folder_scope,
)
from backend.models.connectors.configs import ConnectorConfig
from backend.models.pipelines import (
    ManagedPipelineDefinition,
    ManagedPipelineDefinitionCreate,
    ManagedPipelineDefinitionUpdate,
    ManagedPipelineDependencySpec,
    ManagedPipelineNodeSpec,
    ManagedPipelineNodeType,
    ManagedPipelineTriggerSpec,
    ManagedPipelineTriggerType,
)
from backend.models.projects.projects import Project
from backend.models.transforms import Transform
from backend.modules.managed_pipelines.connector_pipelines.graph import (
    _ensure_connector_completion_trigger,
    _ensure_connector_node,
    _has_dependency,
    _key_fragment,
    _transform_node,
    _unique_graph_key,
)
from backend.modules.managed_pipelines.connector_pipelines.names import (
    _unique_connector_pipeline_name,
)
from backend.modules.managed_pipelines.connector_pipelines.repository import (
    _find_active_connector_definition,
)
from backend.modules.managed_pipelines.definitions.service import (
    create_pipeline_definition,
    get_pipeline_definition,
    update_pipeline_definition,
)
from backend.modules.managed_pipelines.definitions.state import (
    definition_nodes,
    definition_triggers,
    rows_to_node_specs,
    rows_to_trigger_specs,
)
from backend.modules.managed_pipelines.errors import ManagedPipelineConflictError
from backend.modules.managed_pipelines.validation.refs import (
    normalize_transform_operation_overrides_for_pipeline,
    require_project_row,
)

#: A source whose spec features name this root runs live: its pipeline reads
#: each window and maps the rows into the ontology.
LIVE_MAPPED_ROOT = "live_mapped"
LIVE_WINDOW_DELAY_SECONDS = 5


def create_connection_pipeline(
    session: Session,
    *,
    project: Project,
    connector: ConnectorConfig,
    name: str | None,
    actor_id: Optional[uuid.UUID],
) -> ManagedPipelineDefinition:
    """Create an ordinary pipeline that brings this connection's data in.

    A person asks for it from the connection; nothing creates one on its own.
    It holds the connection's sync step and the start that reads what the
    connection receives: a live window for a live source, received webhook
    events for a source that receives them, otherwise a manual run. It lands
    where the request places new items (the Library folder the person chose).
    """
    from backend.core.connectors.webhooks.dispatch import receives_webhooks

    sync_key = "read_live_data" if _is_live(connector) else "sync_connector"
    nodes = [
        ManagedPipelineNodeSpec(
            node_key=sync_key,
            node_type=ManagedPipelineNodeType.CONNECTOR_SYNC.value,
            display_name=connector.display_name or connector.connector_type,
            config={
                "connector_id": str(connector.id),
                "connector_type": connector.connector_type,
                "dispatch_mode": "pipeline",
            },
            position={"x": 0, "y": 0},
        )
    ]
    triggers = [
        ManagedPipelineTriggerSpec(
            trigger_key="manual",
            trigger_type=ManagedPipelineTriggerType.MANUAL.value,
            display_name="Manual run",
            config={},
        )
    ]
    description = f"Brings {connector.display_name} data in."
    if _is_live(connector):
        nodes.append(
            ManagedPipelineNodeSpec(
                node_key="map_into_ontology",
                node_type=ManagedPipelineNodeType.DATATABLE_MATERIALIZATION.value,
                display_name="Map into ontology",
                config={"mode": "apply_mapping"},
                dependencies=[ManagedPipelineDependencySpec(node_key=sync_key)],
                position={"x": 320, "y": 0},
            )
        )
        triggers.append(
            ManagedPipelineTriggerSpec(
                trigger_key="live",
                trigger_type=ManagedPipelineTriggerType.STREAM.value,
                display_name="Live",
                config={
                    "connector_id": str(connector.id),
                    "window_delay_seconds": LIVE_WINDOW_DELAY_SECONDS,
                },
            )
        )
        description = (
            f"Live pipeline for {connector.display_name}: each window reads new readings "
            "into tables and maps them into the ontology."
        )
    elif receives_webhooks(connector):
        triggers.append(
            ManagedPipelineTriggerSpec(
                trigger_key="events",
                trigger_type=ManagedPipelineTriggerType.CONNECTOR_EVENT.value,
                display_name=f"When {connector.display_name} sends events",
                config={"connector_id": str(connector.id)},
            )
        )
    return create_pipeline_definition(
        session,
        project=project,
        body=ManagedPipelineDefinitionCreate(
            project_id=project.id,
            name=(name or "").strip()
            or _unique_connector_pipeline_name(session, project=project, connector=connector),
            description=description,
            triggers_enabled=True,
            nodes=nodes,
            triggers=triggers,
        ),
        actor_id=actor_id,
    )


def ensure_declared_live_pipeline(
    session: Session,
    *,
    project: Project,
    connector: ConnectorConfig,
    actor_id: Optional[uuid.UUID],
) -> ManagedPipelineDefinition | None:
    """One-time helper: the live pipeline for a live connection that is in none.

    Returns None for every other source, and the existing pipeline when one
    already syncs the connection. New connections get theirs from the
    connection page's "Create a pipeline for this connection".
    """

    if not _is_live(connector):
        return None
    session.exec(
        select(ConnectorConfig).where(ConnectorConfig.id == connector.id).with_for_update()
    ).one()
    existing = _find_active_connector_definition(
        session, project=project, connector_id=connector.id
    )
    if existing is not None:
        return existing
    # Connections are not kept in Library folders, so an adopted pipeline
    # starts at the project root, never in anyone's My files.
    with library_folder_scope(None), library_destination_scope("shared"):
        return create_connection_pipeline(
            session, project=project, connector=connector, name=None, actor_id=actor_id
        )


def _is_live(connector: ConnectorConfig) -> bool:
    from backend.modules.managed_pipelines.nodes.connectors import is_live_connector_type

    return is_live_connector_type(connector.connector_type)


def add_downstream_transform_to_connector_pipeline(
    session: Session,
    *,
    project: Project,
    connector_id: uuid.UUID,
    transform_id: uuid.UUID,
    actor_id: Optional[uuid.UUID],
    definition_id: uuid.UUID,
    published_only: bool = False,
    operation_config_overrides: dict[str, Any] | None = None,
) -> ManagedPipelineDefinition:
    """Attach a transform that runs after the connector's sync in an existing pipeline.

    The pipeline is always named by the caller. Pipelines are placed
    deliberately, so this never creates one.
    """

    connector = require_project_row(
        session,
        ConnectorConfig,
        connector_id,
        project,
        "connector_id",
    )
    transform = require_project_row(
        session,
        Transform,
        transform_id,
        project,
        "transform_id",
    )
    if transform.archived_at is not None:
        raise ManagedPipelineConflictError("transform is archived")
    normalized_overrides = normalize_transform_operation_overrides_for_pipeline(
        transform,
        operation_config_overrides,
    )

    definition = get_pipeline_definition(session, project=project, definition_id=definition_id)
    if definition.archived_at is not None:
        raise ManagedPipelineConflictError("cannot update an archived pipeline definition")

    nodes = rows_to_node_specs(definition_nodes(session, definition.id))
    triggers = rows_to_trigger_specs(definition_triggers(session, definition.id))
    changed = False

    connector_node_key, added_connector = _ensure_connector_node(nodes, connector=connector)
    changed = changed or added_connector
    changed = (
        _ensure_connector_completion_trigger(
            triggers,
            connector=connector,
            connector_node_key=connector_node_key,
        )
        or changed
    )

    existing_transform_node = _transform_node(nodes, transform.id)
    if existing_transform_node is None:
        existing_keys = {node.node_key for node in nodes}
        node_key = _unique_graph_key(
            f"run_{_key_fragment(transform.display_name, fallback='transform')}",
            existing_keys,
        )
        config: dict[str, Any] = {"transform_id": str(transform.id)}
        if published_only:
            config["published_only"] = True
        if normalized_overrides:
            config["operation_config_overrides"] = normalized_overrides
        nodes.append(
            ManagedPipelineNodeSpec(
                node_key=node_key,
                node_type=ManagedPipelineNodeType.TRANSFORM_RUN.value,
                display_name=transform.display_name,
                config=config,
                dependencies=[ManagedPipelineDependencySpec(node_key=connector_node_key)],
                position={"x": 320, "y": 120 * max(0, len(nodes) - 1)},
            )
        )
        changed = True
    else:
        if not existing_transform_node.enabled:
            existing_transform_node.enabled = True
            changed = True
        if not _has_dependency(existing_transform_node, connector_node_key):
            existing_transform_node.dependencies.append(
                ManagedPipelineDependencySpec(node_key=connector_node_key)
            )
            changed = True
        if published_only and not existing_transform_node.config.get("published_only"):
            existing_transform_node.config = {
                **(existing_transform_node.config or {}),
                "published_only": True,
            }
            changed = True
        if (
            normalized_overrides
            and existing_transform_node.config.get("operation_config_overrides")
            != normalized_overrides
        ):
            existing_transform_node.config = {
                **(existing_transform_node.config or {}),
                "operation_config_overrides": normalized_overrides,
            }
            changed = True

    if not changed:
        return definition

    return update_pipeline_definition(
        session,
        project=project,
        definition_id=definition.id,
        body=ManagedPipelineDefinitionUpdate(nodes=nodes, triggers=triggers),
        actor_id=actor_id,
    )
