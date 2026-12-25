"""Service prerequisites shared by pipeline runtime and the step inspector."""

import uuid

from backend.core.connectors.security.requirements import (
    ConnectionRequirement,
    require_step_connection,
)
from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.models.connectors.configs import ConnectorConfig


def _inferred_requirement(node, connector_type: str | None = None, *, background=False):
    config = node.config or {}
    if node.node_type == "connector_sync":
        provider = config.get("connector_type") or connector_type
        if provider:
            return ConnectionRequirement(connector_type=provider, background=background)
    if node.node_type == "connector_write":
        from backend.core.connectors.writers.connection import write_requirement

        return write_requirement(
            str(config.get("connector_type") or ""),
            str(config.get("record_type")),
            str(config.get("operation", "create")),
            background=background,
        )
    if node.node_type == "notification" and config.get("destination") == "slack":
        return ConnectionRequirement(
            connector_type="slack", actions=["slack.Message.create"], background=background
        )
    if node.node_type == "notification" and config.get("provider") == "gmail":
        return ConnectionRequirement(
            connector_type="gmail", actions=["gmail.send"], background=background
        )
    return None


def node_connection_requirement(node, connector_type=None, *, background=False):
    from backend.core.connectors.security.dependencies import connection_requirement
    from backend.modules.managed_pipelines.service import ManagedPipelineValidationError

    try:
        return connection_requirement(
            node.config or {},
            inferred=_inferred_requirement(node, connector_type, background=background),
            background=background,
        )
    except ValueError as exc:
        raise ManagedPipelineValidationError(str(exc)) from exc


def check_node_connection(session, *, project, node, actor_id, run, run_node):
    declared = (node.config or {}).get("connection") is not None
    if not declared and node.node_type not in {
        "connector_sync",
        "connector_write",
        "notification",
    }:
        return
    if not declared and node.node_type == "notification" and _inferred_requirement(node) is None:
        return
    value = (node.config or {}).get("connector_id")
    connector_id = uuid.UUID(str(value)) if value else None
    connector = (
        visible_scoped_row_or_none(session, ConnectorConfig, connector_id) if connector_id else None
    )
    if node.node_type == "connector_sync" and connector_id:
        from backend.modules.managed_pipelines.runtime.connector import connector_dispatch_mode

        mode = connector_dispatch_mode(run, node.config or {}, connector_id)
        if mode == "observe":
            return
    requirement = node_connection_requirement(
        node,
        connector.connector_type if connector and connector.project_id == project.id else None,
        background=actor_id is None or run.trigger_reason != "manual",
    )
    if requirement:
        require_step_connection(
            session,
            requirement=requirement,
            project_id=project.id,
            tenant_id=project.tenant_id,
            actor_id=actor_id,
            connector_id=connector_id,
        )
