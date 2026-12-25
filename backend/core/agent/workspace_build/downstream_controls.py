"""Pipeline downstream build controls for the workspace build router."""

from __future__ import annotations

import uuid
from typing import Any

from backend.core.agent.project_capabilities import project_capabilities_or_none
from backend.core.auth.actors import (
    ActorIdentityError,
    ServiceAccountActorError,
    parse_user_actor_id,
)
from backend.core.auth.base import AuthUser
from backend.models.projects.projects import Project


def attach_downstream_transform(
    *,
    session_factory,
    project_id: uuid.UUID,
    auth_user: AuthUser | None,
    tool_input: dict[str, Any],
) -> dict[str, Any]:
    if auth_user is None:
        return {"error": "pipeline_connector_downstream_transform requires an admin user"}
    payload = tool_input.get("payload") or {}
    if not isinstance(payload, dict):
        return {"error": "payload must be an object"}
    try:
        connector_id = uuid.UUID(str(payload.get("connector_id")))
        transform_id = uuid.UUID(str(payload.get("transform_id")))
    except (TypeError, ValueError) as exc:
        return {"error": f"Invalid pipeline downstream payload: {exc}"}
    if not payload.get("definition_id"):
        return {
            "error": (
                "definition_id is required: name the pipeline that syncs this connection. "
                "Create one first if none exists."
            )
        }
    try:
        definition_id = uuid.UUID(str(payload["definition_id"]))
    except (TypeError, ValueError) as exc:
        return {"error": f"Invalid pipeline downstream payload: {exc}"}
    published_only = bool(payload.get("published_only", False))

    from backend.modules.managed_pipelines import (
        ManagedPipelineConflictError,
        ManagedPipelineNotFoundError,
        ManagedPipelineValidationError,
        add_downstream_transform_to_connector_pipeline,
        definition_to_parts,
    )

    try:
        actor_id = parse_user_actor_id(auth_user)
        with session_factory() as session:
            if (
                project_capabilities_or_none(
                    session, project_id, auth_user, "pipeline.automation.manage"
                )
                is None
            ):
                return {
                    "error": (
                        "You do not have permission to add a downstream transform in this project"
                    )
                }
            project = session.get(Project, project_id)
            if project is None:
                return {"error": "Project not found"}
            definition = add_downstream_transform_to_connector_pipeline(
                session,
                project=project,
                connector_id=connector_id,
                transform_id=transform_id,
                definition_id=definition_id,
                published_only=published_only,
                actor_id=actor_id,
            )
            nodes, triggers = definition_to_parts(session, definition)
            session.commit()
            session.refresh(definition)
            return {
                "render_hint": "pipeline_downstream_transform",
                "managed_pipeline": {
                    "definition_id": str(definition.id),
                    "name": definition.name,
                    "triggers_enabled": definition.triggers_enabled,
                    "active_version": definition.active_version,
                },
                "connector_id": str(connector_id),
                "transform_id": str(transform_id),
                "nodes": [
                    {
                        "node_key": node.node_key,
                        "node_type": node.node_type,
                        "display_name": node.display_name,
                        "config": node.config or {},
                        "dependencies": node.dependencies or [],
                    }
                    for node in nodes
                ],
                "triggers": [
                    {
                        "trigger_key": trigger.trigger_key,
                        "trigger_type": trigger.trigger_type,
                        "display_name": trigger.display_name,
                        "config": trigger.config or {},
                        "enabled": trigger.enabled,
                    }
                    for trigger in triggers
                ],
            }
    except ServiceAccountActorError as exc:
        return {"error": str(exc)}
    except ActorIdentityError:
        return {"error": "Invalid caller identity"}
    except (
        ManagedPipelineConflictError,
        ManagedPipelineNotFoundError,
        ManagedPipelineValidationError,
    ) as exc:
        return {"error": str(exc)}
