"""Generate managed-pipeline DAGs for Automation Builder workspaces.

This module is the public entry point (``generate_workflow``) plus a
re-export surface: the actual generation logic lives in the sibling
``generation_*`` submodules. Several private helpers below are imported by
name from outside this package (tests, tool.py, pipeline_controls.py), so
they stay importable from here even though they are implemented elsewhere.
"""

from __future__ import annotations

import uuid
from typing import Any

from pydantic import ValidationError
from sqlalchemy.orm.exc import ObjectDeletedError

from backend.core.agent.contracts import AgentInvocationContext
from backend.core.agent.workflow_automation.contract import workflow_blocker
from backend.core.agent.workflow_automation.generation_core import (
    _generate_workflow_in_session,
)
from backend.core.agent.workflow_automation.generation_live_fit import (
    _validate_stream_workflow_fit,
)
from backend.core.agent.workflow_automation.generation_response import (
    _generation_response,
    _generation_trigger_summary,
)
from backend.core.agent.workflow_automation.generation_validation import (
    normalize_generation_payload,
)
from backend.core.auth.actors import (
    ActorIdentityError,
    ServiceAccountActorError,
    parse_user_actor_id,
)
from backend.core.auth.base import AuthUser

# Re-exports: callers outside this module (tool.py, pipeline_controls.py, and
# unit/integration tests) import these names directly from
# backend.core.agent.workflow_automation.generation. Keep them importable here
# even though the implementations now live in the submodules above.
__all__ = [
    "generate_workflow",
    "_generation_response",
    "_generation_trigger_summary",
    "_validate_stream_workflow_fit",
]


def generate_workflow(
    *,
    session_factory,
    project_id: uuid.UUID,
    conversation_id: uuid.UUID,
    auth_user: AuthUser | None,
    tool_input: dict[str, Any],
    invocation_context: AgentInvocationContext | None = None,
) -> dict[str, Any]:
    if auth_user is None:
        return workflow_blocker("pipeline_generate_workflow requires an admin user")
    payload = tool_input.get("payload") or {}
    if not isinstance(payload, dict):
        return workflow_blocker("payload must be an object")
    try:
        payload = normalize_generation_payload(payload)
    except ValueError as exc:
        return workflow_blocker(str(exc))
    definition_id: uuid.UUID | None = None
    if payload.get("definition_id"):
        try:
            definition_id = uuid.UUID(str(payload["definition_id"]))
        except (TypeError, ValueError) as exc:
            return workflow_blocker(f"payload.definition_id must be a UUID: {exc}")
    name = str(payload.get("name") or "").strip()
    if not name and definition_id is None:
        return workflow_blocker("payload.name is required")
    functions_payload = payload.get("functions") or []
    if not isinstance(functions_payload, list):
        return workflow_blocker("payload.functions must be a list")
    agent_nodes_payload = payload.get("agent_nodes") or []
    if not isinstance(agent_nodes_payload, list):
        return workflow_blocker("payload.agent_nodes must be a list")

    from backend.modules.managed_pipelines import (
        ManagedPipelineConflictError,
        ManagedPipelineNotFoundError,
        ManagedPipelineValidationError,
    )

    try:
        actor_id = parse_user_actor_id(auth_user)
        with session_factory() as session:
            try:
                return _generate_workflow_in_session(
                    session,
                    project_id=project_id,
                    conversation_id=conversation_id,
                    auth_user=auth_user,
                    actor_id=actor_id,
                    payload=payload,
                    functions_payload=functions_payload,
                    agent_nodes_payload=agent_nodes_payload,
                    definition_id=definition_id,
                    name=name,
                    invocation_context=invocation_context,
                )
            except (
                ManagedPipelineConflictError,
                ManagedPipelineNotFoundError,
                ManagedPipelineValidationError,
                ValidationError,
                ValueError,
            ):
                session.rollback()
                raise
    except ServiceAccountActorError as exc:
        return workflow_blocker(str(exc))
    except ActorIdentityError:
        return workflow_blocker("Invalid caller identity")
    except (ManagedPipelineConflictError, ManagedPipelineNotFoundError) as exc:
        return workflow_blocker(str(exc))
    except (ManagedPipelineValidationError, ValidationError, ValueError) as exc:
        return workflow_blocker(str(exc))
    except ObjectDeletedError:
        return workflow_blocker(
            "Pipeline was concurrently deleted while generating; retry the request."
        )
