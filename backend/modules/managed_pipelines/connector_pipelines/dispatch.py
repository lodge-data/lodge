"""Connector safeguards for scheduled pipeline runs."""

from __future__ import annotations

import uuid
from enum import StrEnum
from typing import Any

from sqlalchemy import func, literal, or_
from sqlmodel import Session, col, select

from backend.core.connectors.sources.errors import TRANSIENT_KIND_VALUES
from backend.core.ontology.branch_visibility import is_main_owned
from backend.models.connectors.configs import ConnectorConfig
from backend.models.pipelines import (
    ManagedPipelineDefinition,
    ManagedPipelineRun,
    ManagedPipelineTrigger,
)
from backend.modules.managed_pipelines.connector_pipelines.repository import connector_busy
from backend.modules.managed_pipelines.definitions.state import definition_nodes
from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError


class Readiness(StrEnum):
    READY = "ready"
    # A sync or run is in flight: try again on the next tick.
    WAIT = "wait"
    # A connection is missing, disconnected or failing in a way retrying cannot
    # fix: the schedule must move on instead of retrying every tick.
    HELD = "held"


def connector_pipeline_ready(session: Session, trigger: ManagedPipelineTrigger) -> bool:
    return connector_pipeline_readiness(session, trigger) is Readiness.READY


def connector_pipeline_readiness(session: Session, trigger: ManagedPipelineTrigger) -> Readiness:
    try:
        configs = _scoped_sync_configs(session, trigger)
    except ManagedPipelineValidationError:
        # The trigger names steps the pipeline no longer has: it cannot run as saved.
        return Readiness.HELD
    connector_ids: set[uuid.UUID] = set()
    for config in configs:
        try:
            connector_id = uuid.UUID(str(config.get("connector_id")))
        except (ValueError, TypeError):
            return Readiness.HELD
        connector_ids.add(connector_id)
    connectors = (
        session.exec(
            select(ConnectorConfig)
            .where(col(ConnectorConfig.id).in_(connector_ids))
            .order_by(col(ConnectorConfig.id))
            .with_for_update(skip_locked=True)
        ).all()
        if connector_ids
        else []
    )
    if len(connectors) != len(connector_ids):
        # skip_locked hides a row another transaction holds; only a row that
        # does not exist at all holds the schedule.
        existing = session.exec(
            select(func.count()).where(col(ConnectorConfig.id).in_(connector_ids))
        ).one()
        return Readiness.WAIT if existing == len(connector_ids) else Readiness.HELD
    if any(
        connector.project_id != trigger.project_id
        or connector.tenant_id != trigger.tenant_id
        or not is_main_owned(connector)
        or connector.status == "disconnected"
        or (connector.status == "error" and connector.last_error_kind not in TRANSIENT_KIND_VALUES)
        for connector in connectors
    ):
        return Readiness.HELD
    if not connector_ids:
        return Readiness.READY
    if session.exec(
        select(literal(1)).where(or_(*(connector_busy(value) for value in connector_ids)))
    ).first():
        return Readiness.WAIT
    open_run = session.exec(
        select(ManagedPipelineRun.id)
        .where(ManagedPipelineRun.definition_id == trigger.definition_id)
        .where(col(ManagedPipelineRun.status).in_(["pending", "running"]))
        .limit(1)
    ).first()
    return Readiness.WAIT if open_run is not None else Readiness.READY


def _scoped_sync_configs(session: Session, trigger: ManagedPipelineTrigger) -> list[dict[str, Any]]:
    """Configs of the enabled sync steps this trigger's run would execute.

    A run started from one connection's steps never touches its siblings, so a
    broken sibling must not hold it. Scoped with the same rule the run uses.
    """
    from backend.modules.managed_pipelines.dispatch.trigger_helpers import (
        _trigger_start_node_keys,
        _trigger_target_node_keys,
    )
    from backend.modules.managed_pipelines.runs.scope import run_scope_for_nodes

    definition = session.get(ManagedPipelineDefinition, trigger.definition_id)
    if definition is None:
        raise ManagedPipelineValidationError("the pipeline no longer exists")
    nodes = definition_nodes(session, definition.id)
    scope = run_scope_for_nodes(
        session,
        definition=definition,
        nodes=nodes,
        target_node_keys=_trigger_target_node_keys(trigger),
        start_node_keys=_trigger_start_node_keys(session, trigger),
        include_downstream=True,
    )
    return [
        node.config or {}
        for node in nodes
        if node.node_type == "connector_sync"
        and node.enabled
        and node.node_key in scope.runnable_node_keys
    ]
