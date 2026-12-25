"""Managed-pipeline binding helper for connector OAuth callbacks."""

from __future__ import annotations

import logging
import uuid

from sqlmodel import Session

from backend.models.connectors.configs import ConnectorConfig
from backend.models.pipelines import (
    ManagedPipelineDefinitionUpdate,
    ManagedPipelineDependencySpec,
    ManagedPipelineNodeSpec,
    ManagedPipelineTriggerSpec,
)
from backend.models.projects.projects import Project

logger = logging.getLogger(__name__)


def bind_connector_to_pipeline_node_if_requested(
    session: Session,
    *,
    project: Project,
    connector: ConnectorConfig,
    definition_id_raw: object,
    node_key_raw: object,
    actor_id: uuid.UUID,
) -> None:
    if not definition_id_raw or not isinstance(node_key_raw, str) or not node_key_raw.strip():
        return
    try:
        definition_id = uuid.UUID(str(definition_id_raw))
    except (TypeError, ValueError):
        logger.warning("OAuth connector bind skipped: invalid pipeline_definition_id")
        return
    from backend.modules.managed_pipelines.service import (
        ManagedPipelineConflictError,
        ManagedPipelineNotFoundError,
        ManagedPipelineValidationError,
        definition_to_parts,
        get_pipeline_definition,
        update_pipeline_definition,
    )

    try:
        definition = get_pipeline_definition(
            session,
            project=project,
            definition_id=definition_id,
        )
        nodes, triggers = definition_to_parts(session, definition)
        node_specs: list[ManagedPipelineNodeSpec] = []
        found = False
        for node in nodes:
            config = dict(node.config or {})
            if node.node_key == node_key_raw.strip():
                config.update(
                    {
                        "connector_id": str(connector.id),
                        "connector_type": connector.connector_type,
                        "dispatch_mode": "pipeline",
                        "connector_config": config.get(
                            "connector_config",
                            dict(connector.config_json or {}),
                        ),
                    }
                )
                found = True
            node_specs.append(
                ManagedPipelineNodeSpec(
                    node_key=node.node_key,
                    node_type=node.node_type,
                    display_name=node.display_name,
                    config=config,
                    dependencies=[
                        ManagedPipelineDependencySpec.model_validate(dep)
                        for dep in node.dependencies
                    ],
                    position=node.position,
                    enabled=node.enabled or node.node_key == node_key_raw.strip(),
                )
            )
        if not found:
            logger.warning(
                "OAuth connector bind skipped: pipeline node %s was not found",
                node_key_raw,
            )
            return
        trigger_specs = [
            ManagedPipelineTriggerSpec(
                trigger_key=trigger.trigger_key,
                trigger_type=trigger.trigger_type,
                display_name=trigger.display_name,
                config=trigger.config,
                enabled=trigger.enabled,
                next_fire_at=trigger.next_fire_at,
            )
            for trigger in triggers
        ]
        update_pipeline_definition(
            session,
            project=project,
            definition_id=definition.id,
            body=ManagedPipelineDefinitionUpdate(nodes=node_specs, triggers=trigger_specs),
            actor_id=actor_id,
        )
    except (
        ManagedPipelineConflictError,
        ManagedPipelineNotFoundError,
        ManagedPipelineValidationError,
    ) as exc:
        logger.warning("OAuth connector bind skipped: %s", exc)
